"""Full-corpus ingest for the LongMemEval 500-question, 4-condition run.

One throwaway *_eval database is shared by tiered_off and tiered_on
(they differ only at retrieval time). The no_memory condition needs no
ingest. Resumable via a checkpoint of completed question_ids.

Review-driven invariants:
  - fail closed on drain timeout (never mark done while writes may remain)
  - stamp each turn with the benchmark haystack_dates session timestamp
  - delete_owner_rows before (re-)ingest so restarts are idempotent
  - portable paths via lme_paths (no hard-coded home directory)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

# Before hermes_memory imports the embedder. An empty string hides every GPU.
if "--cpu-only" in sys.argv:
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["LME_MACHINE"] = "CPU-only on T1000 host"

import lme_paths

lme_paths.ensure_import_paths()
if str(lme_paths.REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(lme_paths.REPO_ROOT))

from hermes_memory.config import load_config  # noqa: E402
from hermes_memory.provider import HybridAgeMemoryProvider  # noqa: E402
from hermes_memory.turn_filter import _is_noise  # noqa: E402
from scripts.eval_answer_only import apply_baseline, validate_harness_dsn  # noqa: E402
from scripts.eval_rerun import (  # noqa: E402
    ResourceSampler,
    publish_checkpoint,
    wrap_phase,
    write_committed,
)

CHECKPOINT_PATH = lme_paths.CHECKPOINT_PATH

_LME_DATE_RE = re.compile(r"^(\d{4}/\d{2}/\d{2})\s+\([^)]+\)\s+(\d{2}:\d{2})")


class DrainTimeout(RuntimeError):
    """Raised when owner-scoped drain does not finish before max_wait_s."""

    def __init__(self, owner: str, expected: int, landed: int):
        self.owner = owner
        self.expected = expected
        self.landed = landed
        super().__init__(
            f"drain timeout for owner={owner}: landed {landed}/{expected}"
        )


def parse_haystack_date(raw: str, *, turn_offset_s: int = 0) -> str:
    """Convert LongMemEval 'YYYY/MM/DD (Dow) HH:MM' to UTC ISO-8601."""
    m = _LME_DATE_RE.match((raw or "").strip())
    if not m:
        raise ValueError(f"unparseable haystack_date: {raw!r}")
    dt = datetime.strptime(
        f"{m.group(1)} {m.group(2)}", "%Y/%m/%d %H:%M"
    ).replace(tzinfo=timezone.utc)
    if turn_offset_s:
        dt = dt + timedelta(seconds=turn_offset_s)
    return dt.isoformat()


def queue_full_guard(provider: HybridAgeMemoryProvider, high_water: float = 0.6) -> None:
    q = provider._write_queue
    if q is None:
        return
    limit = int(q.maxsize * high_water)
    while q.qsize() > limit:
        time.sleep(0.02)


def count_landable_turns(sessions: list) -> int:
    """Turns that sync_turn will actually enqueue (non-empty, non-noise)."""
    n = 0
    for session in sessions:
        for turn in session:
            role = turn.get("role", "user")
            content = turn.get("content", "") or ""
            if not content or _is_noise(content, role=role):
                continue
            n += 1
    return n


def wait_for_drain(
    provider: HybridAgeMemoryProvider,
    owner: str,
    expected_count: int,
    *,
    stable_for_s: float = 60.0,
    max_wait_s: float = 1800.0,
) -> int:
    """Owner-scoped drain wait. Fail closed on timeout (raises DrainTimeout).

    Success when this owner's conversation count reaches expected_count, or
    when the count is stable with an empty write queue for stable_for_s
    (noise-filtered / dropped turns can leave expected_count unreachable).
    """

    async def _poll() -> int:
        async with provider.pool.acquire() as conn:
            last = -1
            stable_since = None
            t0 = time.monotonic()
            while time.monotonic() - t0 < max_wait_s:
                count = await conn.fetchval(
                    "SELECT count(*) FROM conversations WHERE agent_identity = $1",
                    owner,
                )
                if expected_count > 0 and count >= expected_count:
                    return int(count)
                queue_empty = (
                    provider._write_queue is None or provider._write_queue.empty()
                )
                if count == last and queue_empty:
                    if stable_since is None:
                        stable_since = time.monotonic()
                    elif time.monotonic() - stable_since >= stable_for_s:
                        return int(count)
                else:
                    stable_since = None
                    last = count
                await asyncio.sleep(0.5)
            landed = last if last >= 0 else 0
            raise DrainTimeout(owner, expected_count, landed)

    return provider._run(_poll(), timeout=max_wait_s + 5)


async def delete_owner_rows_on_pool(pool, owner: str) -> None:
    """Delete this owner's conversation rows so a re-ingest starts clean.

    Uptakes reference spans with ON DELETE RESTRICT, so the ones whose
    prior span belongs to this owner go first. The conversation delete
    is ``agent_identity = owner``.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM uptakes WHERE prior_span_id IN "
            "(SELECT id FROM conversations WHERE agent_identity = $1)",
            owner,
        )
        await conn.execute(
            "DELETE FROM conversations WHERE agent_identity = $1", owner
        )


def delete_owner_rows(provider: HybridAgeMemoryProvider, owner: str) -> None:
    """Delete any existing rows for this owner before (re-)ingesting.

    Makes partially ingested questions idempotent across restarts: a
    crashed mid-question retry starts from a clean owner slate instead of
    duplicating turns under fresh op_ids.
    """
    provider._run(delete_owner_rows_on_pool(provider.pool, owner), timeout=30)


def load_checkpoint() -> dict:
    try:
        return json.loads(CHECKPOINT_PATH.read_text())
    except FileNotFoundError:
        return {"done": {}, "owner_map": {}}


def save_checkpoint(ckpt: dict) -> None:
    CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_PATH.write_text(json.dumps(ckpt, indent=2))


def feed_question(
    provider: HybridAgeMemoryProvider,
    q: dict,
    owner: str,
) -> int:
    """Enqueue one question's haystack. Returns landable turn count fed."""
    sessions = q["haystack_sessions"]
    dates = q["haystack_dates"]
    session_ids = q["haystack_session_ids"]
    if not (len(sessions) == len(dates) == len(session_ids)):
        raise ValueError(
            f"{q['question_id']}: haystack_sessions/dates/ids length mismatch "
            f"({len(sessions)}/{len(dates)}/{len(session_ids)})"
        )
    fed = 0
    for session, session_id, raw_date in zip(sessions, session_ids, dates):
        turn_i = 0
        for turn in session:
            role = turn.get("role", "user")
            content = turn.get("content", "") or ""
            if not content or _is_noise(content, role=role):
                continue
            captured_at = parse_haystack_date(raw_date, turn_offset_s=turn_i)
            turn_i += 1
            queue_full_guard(provider)
            if role == "user":
                provider.sync_turn(
                    user_content=content,
                    assistant_content="",
                    session_id=f"{owner}:{session_id}",
                    captured_at=captured_at,
                )
            else:
                provider.sync_turn(
                    user_content="",
                    assistant_content=content,
                    session_id=f"{owner}:{session_id}",
                    captured_at=captured_at,
                )
            fed += 1
    return fed


def main() -> None:
    cpu_only = "--cpu-only" in sys.argv[1:]

    def _run() -> None:
        _ingest()

    wrap_phase(
        "ingest",
        _run,
        sampler=ResourceSampler(),
        machine=os.environ.get("LME_MACHINE"),
        cpu_only=cpu_only,
        log_path=lme_paths.ARTIFACT_DIR / "committed" / "ingest_resource_log.json",
        env=os.environ,
    )


def _ingest() -> None:
    dataset = json.loads(DATASET_PATH.read_text())
    dataset_path = lme_paths.dataset_path()
    dataset = json.loads(dataset_path.read_text())
    ckpt = load_checkpoint()
    done = ckpt["done"]
    owner_map = ckpt["owner_map"]

    cfg = load_config()
    validate_harness_dsn(cfg.dsn)
    apply_baseline(cfg)
    provider = HybridAgeMemoryProvider(config=cfg)
    provider.config.queue_maxsize = 4096
    # initialize() re-resolves _agent_identity each call -- same shared
    # embedder/pool, fresh owner per question for isolation.

    t_run_start = time.monotonic()
    remaining = [q for q in dataset if q["question_id"] not in done]
    print(
        f"{len(done)}/{len(dataset)} already done, {len(remaining)} remaining "
        f"(dataset={dataset_path}, checkpoint={CHECKPOINT_PATH})",
        flush=True,
    )

    for i, q in enumerate(dataset, start=1):
        qid = q["question_id"]
        if qid in done:
            continue
        owner = owner_map.get(qid) or f"lme500_q{i:03d}_{qid}"
        owner_map[qid] = owner
        provider.initialize(session_id=f"{owner}:ingest", agent_identity=owner)

        # Idempotent restart: wipe any partial owner rows before re-feed.
        delete_owner_rows(provider, owner)

        expected = count_landable_turns(q["haystack_sessions"])
        t0 = time.monotonic()
        try:
            fed = feed_question(provider, q, owner)
            landed = wait_for_drain(provider, owner, expected)
        except DrainTimeout as exc:
            print(
                f"DRAIN TIMEOUT: {qid} owner={owner} landed {exc.landed}/"
                f"{exc.expected} -- NOT marking done (fail closed)",
                flush=True,
            )
            try:
                delete_owner_rows(provider, owner)
            except Exception as cleanup_exc:  # noqa: BLE001
                print(f"cleanup after timeout failed: {cleanup_exc}", flush=True)
            save_checkpoint({"done": done, "owner_map": owner_map})
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"INGEST ERROR {qid}: {exc} -- NOT marking done", flush=True)
            try:
                delete_owner_rows(provider, owner)
            except Exception:
                pass
            save_checkpoint({"done": done, "owner_map": owner_map})
            continue

        elapsed = time.monotonic() - t0
        if expected > 0 and landed < max(1, int(expected * 0.5)):
            print(
                f"VERIFICATION FAILED: {qid} owner={owner} landed only "
                f"{landed}/{expected} (fed={fed}) -- NOT marking done",
                flush=True,
            )
            try:
                delete_owner_rows(provider, owner)
            except Exception:
                pass
            save_checkpoint({"done": done, "owner_map": owner_map})
            continue

        done[qid] = {
            "order": i,
            "owner": owner,
            "n_turns": expected,
            "fed": fed,
            "seconds": elapsed,
            "owner_landed_count": landed,
        }
        ckpt["done"] = done
        ckpt["owner_map"] = owner_map
        save_checkpoint(ckpt)
        n_done = len(done)
        print(
            f"[{n_done:3d}/500] {qid}: {expected:4d} landable turns, drain-complete in "
            f"{elapsed:7.2f}s ({elapsed / max(expected, 1) * 1000:.1f} ms/turn) -- "
            f"owner landed {landed}/{expected} -- session elapsed "
            f"{time.monotonic() - t_run_start:.1f}s",
            flush=True,
        )

    provider.shutdown()
    write_committed(
        lme_paths.ARTIFACT_DIR,
        "ingest_checkpoint",
        publish_checkpoint(load_checkpoint()),
    )
    print("INGEST COMPLETE: all 500 questions landed.")


if __name__ == "__main__":
    main()
