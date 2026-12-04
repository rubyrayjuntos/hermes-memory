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

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Before hermes_memory imports the embedder. An empty string hides every GPU.
if "--cpu-only" in sys.argv:
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["LME_MACHINE"] = "CPU-only on T1000 host"


def _argv_value(flag: str) -> str | None:
    for i, arg in enumerate(sys.argv):
        if arg == flag and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if arg.startswith(flag + "="):
            return arg.split("=", 1)[1]
    return None


def _preparse_shards() -> int:
    try:
        return max(1, int(_argv_value("--shards") or 1))
    except ValueError:
        return 1


# Shard processes never initialise CUDA: live (cache-miss) embeds are CPU-only.
# The mode is decided here, before any model library loads, and re-checked in
# build_provider() with an explicit CPU-provider session.
if _preparse_shards() > 1 or _argv_value("--live-embed-device") in ("cpu", "server"):
    os.environ["CUDA_VISIBLE_DEVICES"] = ""

import lme_paths  # noqa: E402

lme_paths.ensure_import_paths()
if str(lme_paths.REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(lme_paths.REPO_ROOT))

from scripts.eval_answer_only import apply_baseline, validate_harness_dsn  # noqa: E402
from scripts.eval_rerun import (  # noqa: E402
    ResourceSampler,
    publish_checkpoint,
    wrap_phase,
    write_committed,
)
from scripts.lme_embed_cache import (  # noqa: E402
    EmbedCache,
    apply_live_embed_env,
    assert_no_cuda,
    cache_coverage,
    install_cache_embedder,
    iter_landable_texts,
    prepare_live_embedder,
    resolve_live_embed_device,
)
from scripts.lme_embed_client import check_server_url  # noqa: E402
from scripts.lme_ingest_tools import (  # noqa: E402
    ExtractionDrainTimeout,
    QueueNotIdle,
    StageProfiler,
    await_queue_idle,
    extraction_backlog,
    install_ingest_profiler,
    merge_checkpoints,
    reconcile_done,
    select_shard,
    shard_checkpoint_path,
    wait_for_extraction_drain,
)

from hermes_memory.config import load_config  # noqa: E402
from hermes_memory.embed import Embedder  # noqa: E402
from hermes_memory.provider import HybridAgeMemoryProvider  # noqa: E402
from hermes_memory.turn_filter import _is_noise  # noqa: E402

CHECKPOINT_PATH = lme_paths.CHECKPOINT_PATH
EXTRACTION_MAX_WAIT_S = float(os.environ.get("LME_EXTRACTION_MAX_WAIT_S", "1800"))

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


def load_checkpoint(path: Path | None = None) -> dict:
    try:
        return json.loads((path or CHECKPOINT_PATH).read_text())
    except FileNotFoundError:
        return {"done": {}, "owner_map": {}}


def save_checkpoint(ckpt: dict, path: Path | None = None) -> None:
    dest = path or CHECKPOINT_PATH
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(ckpt, indent=2))


def load_dataset() -> list:
    """The pinned LongMemEval-S file, resolved through lme_paths (LME_DATASET_PATH)."""
    return json.loads(lme_paths.dataset_path().read_text())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="LongMemEval 500 ingest (eval databases only)")
    ap.add_argument("--cpu-only", action="store_true",
                    help="hide CUDA; label the arm 'CPU-only on T1000 host'")
    ap.add_argument("--shards", type=int, default=1,
                    help="split questions across K processes by dataset order")
    ap.add_argument("--shard-index", type=int, default=0, help="this process's shard, 0..K-1")
    ap.add_argument("--merge-shards", type=int, default=0, metavar="K",
                    help="merge K shard checkpoints into the canonical checkpoint and exit")
    ap.add_argument("--embed-cache", default=None,
                    help="directory built by scripts/lme_embed_cache.py (cache-first embedder)")
    ap.add_argument("--live-embed-device", choices=("cpu", "auto", "server"), default=None,
                    help="where cache-miss embeds (noun labels, claim texts) run. Default: cpu "
                         "when --shards > 1, auto otherwise. 'server' sends them to the shared "
                         "GPU embed server (--embed-server); shards still never touch CUDA")
    ap.add_argument("--embed-server", default=None, metavar="URL",
                    help="loopback URL of scripts/lme_embed_server.py (with --live-embed-device server)")
    ap.add_argument("--embed-server-fallback", choices=("cpu",), default=None,
                    help="explicit opt-in: embed on this shard's CPU if the server fails "
                         "(counted in the profile). Without it a server failure fails closed")
    ap.add_argument("--live-memo-size", type=int, default=20000,
                    help="entries in the in-memory LRU in front of live embeds (0 = off; ~3 KB each)")
    ap.add_argument("--require-full-cache", action="store_true",
                    help="abort if any of this shard's turn texts is missing from the cache "
                         "(default: warn)")
    ap.add_argument("--profile", action="store_true", help="per-stage timers -> committed JSON")
    ap.add_argument("--profile-arm", default="run", help="label for the profile file (A, B, C...)")
    ap.add_argument("--only", default=None, help="JSON file with question_ids to ingest")
    ap.add_argument("--limit", type=int, default=0, help="ingest only the first N selected questions")
    args = ap.parse_args(argv)
    if args.shards < 1 or not 0 <= args.shard_index < args.shards:
        ap.error(f"--shard-index must be in 0..{args.shards - 1}")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", args.profile_arm):
        ap.error("--profile-arm must be 1-32 letters, digits, '-' or '_'")
    return args


def effective_live_device(args: argparse.Namespace) -> str:
    return resolve_live_embed_device(args.live_embed_device, args.shards)


def validate_args(args: argparse.Namespace) -> None:
    """Run-time rules that parse_args leaves alone."""
    device = effective_live_device(args)
    if device == "server":
        if not args.embed_server:
            raise SystemExit("refusing: --live-embed-device server needs --embed-server URL")
        check_server_url(args.embed_server)
    elif args.embed_server or args.embed_server_fallback:
        raise SystemExit("refusing: --embed-server and --embed-server-fallback need "
                         "--live-embed-device server")
    if args.live_memo_size < 0:
        raise SystemExit("refusing: --live-memo-size must be >= 0")
    if args.shards > 1 and not args.embed_cache:
        raise SystemExit(
            "refusing: a sharded ingest needs --embed-cache (build it once on the GPU with "
            "scripts/lme_embed_cache.py --device cuda); without it every shard embeds every "
            "turn on its own CPU"
        )


def build_provider(cfg, args: argparse.Namespace) -> HybridAgeMemoryProvider:
    """Create the provider after the live embedder is pinned to its device."""
    device = effective_live_device(args)
    apply_live_embed_env(device, os.environ)
    prepare_live_embedder(cfg.embed_url, cfg.embed_model, cfg.embed_dim, device=device,
                          server_url=args.embed_server,
                          server_fallback=args.embed_server_fallback)
    return HybridAgeMemoryProvider(config=cfg)


def _server_client(embedder):
    """The embed-server client behind a cache wrapper, or the bare client itself."""
    return getattr(embedder, "inner", embedder)


def server_error_count(embedder) -> int:
    """Embed-server request failures so far (0 when this run has no server client).

    Pass ``provider.embedder``: it is the cache wrapper with ``--embed-cache``, else the
    bare client, so the check does not depend on a cache being configured.
    """
    stats = getattr(_server_client(embedder), "client_stats", None)
    if not callable(stats):
        return 0
    s = stats()
    # errors the opt-in CPU fallback recovered do not fail a question
    return int(s.get("unrecovered_errors", s["errors"]))


def server_failure_reason(embedder, errors_before: int) -> str | None:
    """Fail-closed code when the embed server failed during this question."""
    return "embed_server_error" if server_error_count(embedder) > errors_before else None


def checkpoint_path(args: argparse.Namespace) -> Path:
    return shard_checkpoint_path(CHECKPOINT_PATH, args.shards, args.shard_index)


def _shard_suffix(args: argparse.Namespace) -> str:
    return "" if args.shards == 1 else f"_shard{args.shard_index}of{args.shards}"


def pick_questions(dataset: list, args: argparse.Namespace) -> list:
    """(order, question) pairs for this process, in dataset order."""
    rows = [(order, q) for order, q in enumerate(dataset, start=1)]
    if args.only:
        wanted = set(json.loads(Path(args.only).read_text())["question_ids"])
        rows = [(o, q) for o, q in rows if q["question_id"] in wanted]
    if args.limit:
        rows = rows[: args.limit]
    # Shard by position in the selected list. For the full 500 this is dataset
    # order; for a small --only list it keeps the shards balanced.
    return [row for _, row in select_shard(rows, args.shards, args.shard_index)]


def wait_for_extraction(provider: HybridAgeMemoryProvider, owner: str, *,
                        max_wait_s: float = EXTRACTION_MAX_WAIT_S) -> dict:
    """Fail-closed gate: no live extraction jobs and no grounded claim without fact_vec."""

    async def _gate() -> dict:
        async with provider.pool.acquire() as conn:
            async def _counts() -> dict:
                return await extraction_backlog(conn, owner)

            return await wait_for_extraction_drain(_counts, max_wait_s=max_wait_s, poll_s=0.5)

    return provider._run(_gate(), timeout=max_wait_s + 10)


def wait_for_write_queue(provider: HybridAgeMemoryProvider, *, max_wait_s: float = 1800.0) -> None:
    """Every enqueued turn finished _awrite_turn (reception, job enqueue, graph)."""
    q = provider._write_queue
    if q is None:
        return
    provider._run(await_queue_idle(q, timeout_s=max_wait_s), timeout=max_wait_s + 5)


def owner_conversation_count(provider: HybridAgeMemoryProvider, owner: str) -> int:
    async def _count() -> int:
        async with provider.pool.acquire() as conn:
            return int(await conn.fetchval(
                "SELECT count(*) FROM conversations WHERE agent_identity = $1", owner))

    return provider._run(_count(), timeout=30)


def reconcile_checkpoint(provider: HybridAgeMemoryProvider, done: dict, qids: set) -> list:
    """Drop checkpointed questions whose rows or extraction state are not in the DB.

    Needed because synchronous_commit = off can lose acknowledged commits on a
    database crash after the JSON checkpoint recorded the question.
    """
    owners = {q: m["owner"] for q, m in done.items() if q in qids and m.get("owner")}
    if not owners:
        return []

    async def _read():
        async with provider.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT agent_identity, count(*)::int AS n FROM conversations "
                "WHERE agent_identity = ANY($1::text[]) GROUP BY 1",
                sorted(set(owners.values())),
            )
            landed = {r["agent_identity"]: int(r["n"]) for r in rows}
            backlog = {o: await extraction_backlog(conn, o) for o in set(owners.values())}
        return landed, backlog

    landed, backlog = provider._run(_read(), timeout=300)
    stale = reconcile_done({q: done[q] for q in owners}, landed, backlog)
    for qid in stale:
        done.pop(qid, None)
    return stale


def read_synchronous_commit(provider: HybridAgeMemoryProvider) -> str:
    async def _show() -> str:
        async with provider.pool.acquire() as conn:
            return str(await conn.fetchval("SHOW synchronous_commit"))

    try:
        return provider._run(_show(), timeout=10)
    except Exception:  # noqa: BLE001
        return "not measured yet"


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


def main(argv: list[str] | None = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    validate_args(args)
    if args.merge_shards:
        merge_shard_checkpoints(args.merge_shards)
        return

    def _run() -> None:
        _ingest(args)

    wrap_phase(
        "ingest",
        _run,
        sampler=ResourceSampler(),
        machine=os.environ.get("LME_MACHINE"),
        cpu_only=args.cpu_only,
        log_path=lme_paths.ARTIFACT_DIR / "committed"
        / f"ingest_resource_log{_shard_suffix(args)}.json",
        env=os.environ,
    )


def merge_shard_checkpoints(shards: int) -> None:
    paths = [shard_checkpoint_path(CHECKPOINT_PATH, shards, i) for i in range(shards)]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise SystemExit(f"missing shard checkpoints: {missing}")
    merged = merge_checkpoints([load_checkpoint(p) for p in paths])
    merged["shards"] = shards
    save_checkpoint(merged)
    write_committed(lme_paths.ARTIFACT_DIR, "ingest_checkpoint", publish_checkpoint(merged))
    print(f"merged {shards} shards: {len(merged['done'])} questions done -> {CHECKPOINT_PATH}")


def _fail_code(exc: BaseException) -> str:
    if isinstance(exc, ExtractionDrainTimeout):
        return exc.reason
    if isinstance(exc, DrainTimeout):
        return "drain_timeout"
    if isinstance(exc, QueueNotIdle):
        return "queue_not_idle"
    return "ingest_error"


def _embed_server_profile(embedder):
    inner = _server_client(embedder)
    client_stats = getattr(inner, "client_stats", None)
    if not callable(client_stats):
        return "off"
    fetch = getattr(inner, "fetch_server_stats", None)
    return {"client": client_stats(),
            "server": fetch() if callable(fetch) else "not measured yet"}


def write_profile(args, profiler, *, landed_total, sync_commit, cache_embedder, live_device,
                  coverage, live_embedder=None) -> Path:
    report = profiler.report(landed_turns=landed_total)
    report.update({
        "arm": args.profile_arm,
        "machine": os.environ.get("LME_MACHINE") or "not measured yet",
        "shards": args.shards,
        "shard_index": args.shard_index,
        "synchronous_commit": sync_commit,
        "live_embed_device": live_device,
        "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES", "unset"),
        "cache_coverage": coverage if coverage is not None else "not measured yet",
        "embed_cache": cache_embedder.stats() if cache_embedder else "off",
        "embed_server": _embed_server_profile(live_embedder or cache_embedder),
    })
    return write_committed(lme_paths.ARTIFACT_DIR, "ingest_profile", report,
                           namespace=f"{args.profile_arm}{_shard_suffix(args)}")


def _ingest(args: argparse.Namespace) -> None:
    dataset = load_dataset()
    ck_path = checkpoint_path(args)
    ckpt = load_checkpoint(ck_path)
    done = ckpt["done"]
    owner_map = ckpt["owner_map"]

    cfg = load_config()
    validate_harness_dsn(cfg.dsn)
    apply_baseline(cfg)
    provider = build_provider(cfg, args)
    provider.config.queue_maxsize = 4096
    # initialize() re-resolves _agent_identity each call -- same shared
    # embedder/pool, fresh owner per question for isolation.

    cache = EmbedCache.load(args.embed_cache) if args.embed_cache else None
    cache_embedder = None
    profiler = StageProfiler()  # question records are always kept; stage timers need --profile
    selected = pick_questions(dataset, args)
    live_device = effective_live_device(args)
    coverage = None
    if cache is not None:
        coverage = cache_coverage(
            iter_landable_texts(dataset, {q["question_id"] for _, q in selected}),
            cache, Embedder(url="", model=cfg.embed_model, dim=cfg.embed_dim))
        print(f"cache preflight: {coverage['covered']}/{coverage['unique_texts']} unique turn "
              f"texts cached ({coverage['pct']}%); claim texts and noun labels are never cached "
              f"and embed live on the {live_device.upper()}", flush=True)
        if coverage["missing"]:
            msg = (f"{coverage['missing']} turn texts are not in the embed cache; they will "
                   f"embed live on the {live_device.upper()}. Rebuild the cache first "
                   f"(scripts/lme_embed_cache.py --device cuda).")
            if args.require_full_cache:
                raise SystemExit("refusing: " + msg)
            print("WARNING: " + msg, flush=True)
    if done:
        # Read-only check of already-checkpointed owners before resuming.
        provider.initialize(session_id="lme500:reconcile", agent_identity="lme500_reconcile")
        stale = reconcile_checkpoint(provider, done, {q["question_id"] for _, q in selected})
        if stale:
            print(f"RECONCILE: {len(stale)} checkpointed question(s) no longer match the "
                  f"database and will be re-ingested: {stale}", flush=True)
            save_checkpoint({**ckpt, "done": done, "owner_map": owner_map}, ck_path)
    remaining = [(o, q) for o, q in selected if q["question_id"] not in done]
    t_run_start = time.monotonic()
    print(
        f"shard {args.shard_index}/{args.shards}: {len(selected) - len(remaining)} of "
        f"{len(selected)} selected already done, {len(remaining)} remaining "
        f"(checkpoint={ck_path}, embed_cache={'on' if cache else 'off'})",
        flush=True,
    )
    landed_total = 0
    sync_commit = "not measured yet"

    for i, q in remaining:
        qid = q["question_id"]
        owner = owner_map.get(qid) or f"lme500_q{i:03d}_{qid}"
        owner_map[qid] = owner
        provider.initialize(session_id=f"{owner}:ingest", agent_identity=owner)
        if cache is not None and cache_embedder is None:
            cache_embedder = install_cache_embedder(provider, cache,
                                                    memo_size=args.live_memo_size)
            cache_embedder.live_device = live_device
            assert_no_cuda(cache_embedder.inner) if live_device == "cpu" else None
        if args.profile:
            install_ingest_profiler(provider, profiler)
        if sync_commit == "not measured yet":
            sync_commit = read_synchronous_commit(provider)

        # Idempotent restart: wipe any partial owner rows before re-feed.
        delete_owner_rows(provider, owner)

        expected = count_landable_turns(q["haystack_sessions"])
        t0 = time.monotonic()
        diag: dict = {"drain_wait_s": None, "queue_wait_s": None, "extraction_wait_s": None,
                      "claims_missing_vec": None, "pending_jobs": None, "parked_jobs": None}
        failed_before = cache_embedder.live_failed if cache_embedder is not None else None
        server_errors_before = server_error_count(provider.embedder)
        extraction: dict = {}
        landed = 0
        fed = 0
        fail_reason = None
        try:
            fed = feed_question(provider, q, owner)
            t = time.monotonic()
            wait_for_drain(provider, owner, expected)
            diag["drain_wait_s"] = round(time.monotonic() - t, 3)
            t = time.monotonic()
            wait_for_write_queue(provider)
            diag["queue_wait_s"] = round(time.monotonic() - t, 3)
            t = time.monotonic()
            try:
                extraction = wait_for_extraction(provider, owner)
            finally:
                diag["extraction_wait_s"] = round(time.monotonic() - t, 3)
            landed = owner_conversation_count(provider, owner)
        except (DrainTimeout, QueueNotIdle, ExtractionDrainTimeout) as exc:
            fail_reason = _fail_code(exc)
            if isinstance(exc, ExtractionDrainTimeout):
                extraction = exc.counts
            print(f"DRAIN FAILED ({fail_reason}): {qid} owner={owner}: {exc} -- NOT marking "
                  f"done (fail closed)", flush=True)
        except Exception as exc:  # noqa: BLE001
            fail_reason = "ingest_error"
            print(f"INGEST ERROR {qid}: {type(exc).__name__} -- NOT marking done", flush=True)
        for key in ("claims_missing_vec", "pending_jobs", "parked_jobs"):
            if extraction.get(key) is not None:
                diag[key] = extraction[key]
        diag["live_embed_failed"] = (
            cache_embedder.live_failed - failed_before if cache_embedder is not None
            else "not measured yet"
        )
        elapsed = time.monotonic() - t0
        server_reason = server_failure_reason(provider.embedder, server_errors_before)
        if server_reason is not None and fail_reason in (None, "extraction_stuck",
                                                         "extraction_timeout", "ingest_error"):
            fail_reason = server_reason  # the server failing is the root cause
        if fail_reason is None and expected > 0 and landed < max(1, int(expected * 0.5)):
            fail_reason = "verification_failed"
            print(
                f"VERIFICATION FAILED: {qid} owner={owner} landed only "
                f"{landed}/{expected} (fed={fed}) -- NOT marking done",
                flush=True,
            )

        if fail_reason is not None:
            profiler.question_failed(qid, reason=fail_reason, landable=expected,
                                     seconds=elapsed, **diag)
            failed = ckpt.setdefault("failed", {})
            failed[qid] = {"reason": fail_reason, "claims_missing_vec": diag["claims_missing_vec"],
                           "live_embed_failed": diag["live_embed_failed"]}
            try:
                delete_owner_rows(provider, owner)
            except Exception as cleanup_exc:  # noqa: BLE001
                print(f"cleanup after failure failed: {type(cleanup_exc).__name__}", flush=True)
            save_checkpoint({**ckpt, "done": done, "owner_map": owner_map}, ck_path)
            if args.profile:
                write_profile(args, profiler, landed_total=landed_total, sync_commit=sync_commit,
                              cache_embedder=cache_embedder, live_device=live_device,
                              coverage=coverage, live_embedder=provider.embedder)
            if fail_reason == "embed_server_error":
                provider.shutdown()
                raise SystemExit(
                    "reason=embed_server_error: the embed server stopped answering; this shard "
                    "stopped (fail closed, nothing fell back to the CPU). Restart the server and "
                    "re-run this shard to resume.")
            continue

        done[qid] = {
            "order": i,
            "owner": owner,
            "n_turns": expected,
            "fed": fed,
            "seconds": elapsed,
            "owner_landed_count": landed,
            "extraction_parked_jobs": extraction["parked_jobs"],
        }
        ckpt.get("failed", {}).pop(qid, None)
        landed_total += landed
        profiler.question(qid, landable=expected, seconds=elapsed, **diag)
        ckpt["done"] = done
        ckpt["owner_map"] = owner_map
        ckpt["synchronous_commit"] = sync_commit
        if args.shards > 1:
            ckpt["shard"] = {"shards": args.shards, "index": args.shard_index}
        if cache_embedder is not None:
            ckpt["embed_cache"] = {**cache_embedder.stats(), "coverage": coverage}
        save_checkpoint(ckpt, ck_path)
        print(
            f"[{len(done):3d}/{len(selected)}] {qid}: {expected:4d} landable turns, "
            f"drain+extraction complete in {elapsed:7.2f}s "
            f"({elapsed / max(expected, 1) * 1000:.1f} ms/turn) -- owner landed "
            f"{landed}/{expected} -- session elapsed {time.monotonic() - t_run_start:.1f}s",
            flush=True,
        )

    provider.shutdown()
    published = publish_checkpoint(load_checkpoint(ck_path))
    write_committed(lme_paths.ARTIFACT_DIR, "ingest_checkpoint", published,
                    namespace=_shard_suffix(args).lstrip("_") or None)
    if args.profile:
        dest = write_profile(args, profiler, landed_total=landed_total, sync_commit=sync_commit,
                             cache_embedder=cache_embedder, live_device=live_device,
                             coverage=coverage, live_embedder=provider.embedder)
        print(f"profile written: {dest}", flush=True)
    n_failed = len([q for _, q in selected if q["question_id"] not in done])
    print(f"INGEST COMPLETE: {len(selected) - n_failed}/{len(selected)} selected questions "
          f"landed" + (f"; {n_failed} failed closed (see profile failed_questions): re-run this "
                       f"shard to retry them" if n_failed else "."))


if __name__ == "__main__":
    main()
