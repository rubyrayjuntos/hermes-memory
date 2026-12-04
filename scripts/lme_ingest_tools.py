"""Sharding, per-stage profiling, and the extraction drain gate for the LME ingest.

Harness-side only. Nothing here changes what the provider writes:

- ``select_shard`` splits the 500 questions by dataset order so K processes can
  ingest disjoint owners in parallel (owners are per question, so writes do not
  overlap). Owner names keep the dataset order number.
- ``StageProfiler`` wraps provider / store / embedder methods on the instance
  to accumulate wall time per write-path stage. Stages run concurrently with
  the in-process extraction loop, so stage sums can exceed wall time.
- ``wait_for_extraction_drain`` fails closed until this owner has no live
  extraction jobs and no grounded claim without a ``fact_vec``. The old drain
  only counted ``conversations`` rows, so the hybrid arm (``claims.fact_vec``,
  written only by ``extract_publish.py``) could start on a half-built database.
"""
from __future__ import annotations

import contextvars
import functools
import re
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

JOB_MAX_ATTEMPTS = 5  # mirrors hermes_memory.store_jobs.JOB_MAX_ATTEMPTS

# A leased job on its last attempt is still running until its lease expires
# (job_claim increments attempts when it leases), so it counts as pending.
EXTRACTION_BACKLOG_SQL = (
    "SELECT count(*) FILTER (WHERE (status IN ('pending', 'retryable') AND attempts < $2) "
    "OR (status = 'leased' AND (attempts < $2 OR lease_expires_at > now())))::int "
    "AS pending_jobs, "
    "count(*) FILTER (WHERE status = 'failed' "
    "OR (status IN ('pending', 'retryable') AND attempts >= $2) "
    "OR (status = 'leased' AND attempts >= $2 "
    "AND (lease_expires_at IS NULL OR lease_expires_at <= now())))::int AS parked_jobs "
    "FROM durable_job WHERE owner = $1 AND kind IN ('extract_rules', 'extract_model')"
)
CLAIMS_MISSING_VEC_SQL = (
    "SELECT count(*)::int FROM claims WHERE owner = $1 AND status = 'grounded' "
    "AND valid_to IS NULL AND fact_text IS NOT NULL AND fact_vec IS NULL"
)


# -- shards -------------------------------------------------------------------


def select_shard(dataset: Sequence[dict], shards: int, shard_index: int) -> List[Tuple[int, dict]]:
    """(order, question) pairs for this shard; order is the 1-based dataset position."""
    if shards < 1:
        raise ValueError("shards must be >= 1")
    if not 0 <= shard_index < shards:
        raise ValueError(f"shard index {shard_index} out of range for {shards} shards")
    return [(order, q) for order, q in enumerate(dataset, start=1)
            if (order - 1) % shards == shard_index]


def shard_checkpoint_path(base: Path, shards: int, shard_index: int) -> Path:
    if shards == 1:
        return base
    return base.with_name(f"{base.stem}.shard{shard_index}of{shards}{base.suffix}")


def merge_checkpoints(ckpts: Sequence[dict]) -> dict:
    """Union shard checkpoints. Refuses a question done in two shards or mixed caches."""
    done: Dict[str, Any] = {}
    owner_map: Dict[str, str] = {}
    cache_sha: Optional[str] = None
    hits = misses = live_failed = 0
    any_cache = False
    for ck in ckpts:
        for qid, meta in (ck.get("done") or {}).items():
            if qid in done:
                raise ValueError(f"question {qid} is done in more than one shard")
            done[qid] = meta
        for qid, owner in (ck.get("owner_map") or {}).items():
            if owner_map.get(qid, owner) != owner:
                raise ValueError(f"question {qid} has two owners")
            owner_map[qid] = owner
        ec = ck.get("embed_cache")
        if ec:
            any_cache = True
            sha = ec.get("cache_sha256")
            if cache_sha is not None and sha != cache_sha:
                raise ValueError("shards used different embed cache files")
            cache_sha = sha
            hits += int(ec.get("hits") or 0)
            misses += int(ec.get("misses") or 0)
            live_failed += int(ec.get("live_failed") or 0)
    merged: Dict[str, Any] = {"done": done, "owner_map": owner_map}
    if any_cache:
        merged["embed_cache"] = {"cache_sha256": cache_sha, "hits": hits, "misses": misses,
                               "live_failed": live_failed}
    return merged


# -- profiler -----------------------------------------------------------------

_ACTIVE_GROUPS: contextvars.ContextVar[frozenset] = contextvars.ContextVar(
    "lme_profile_groups", default=frozenset()
)


_REASON_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")


class StageProfiler:
    """Wall time and call counts per stage. Holds no text."""

    NOTE = ("Stage timers are wall time inside each call. The extraction loop runs "
            "concurrently on the same event loop, so stages overlap and their sum can "
            "exceed question wall time.")

    def __init__(self, clock: Callable[[], float] = time.perf_counter):
        self._clock = clock
        self._lock = threading.Lock()
        self._stages: Dict[str, List[float]] = {}
        self._questions: List[dict] = []
        self._failed: List[dict] = []

    def record(self, stage: str, seconds: float) -> None:
        with self._lock:
            row = self._stages.setdefault(stage, [0, 0.0])
            row[0] += 1
            row[1] += seconds

    def wrap_async(self, obj: Any, attr: str, stage: str, *, group: Optional[str] = None,
                   only_if: Optional[Callable[[Any], bool]] = None) -> None:
        original = getattr(obj, attr, None)
        if original is None or getattr(original, "_lme_profiled", False):
            return
        prof = self

        @functools.wraps(original)
        async def wrapper(*args, **kwargs):
            active = _ACTIVE_GROUPS.get()
            if group is not None and group in active:
                return await original(*args, **kwargs)
            token = _ACTIVE_GROUPS.set(active | {group}) if group is not None else None
            t0 = prof._clock()
            try:
                result = await original(*args, **kwargs)
            finally:
                if token is not None:
                    _ACTIVE_GROUPS.reset(token)
            if only_if is None or only_if(result):
                prof.record(stage, prof._clock() - t0)
            return result

        wrapper._lme_profiled = True  # type: ignore[attr-defined]
        setattr(obj, attr, wrapper)

    def question(self, question_id: str, *, landable: int, seconds: float, **extra: Any) -> None:
        with self._lock:
            self._questions.append({
                "question_id": question_id,
                "landable": int(landable),
                "seconds": round(float(seconds), 3),
                "ms_per_turn": round(seconds / max(landable, 1) * 1000.0, 1),
                **extra,
            })

    def question_failed(self, question_id: str, *, reason: str, landable: int, seconds: float,
                        **extra: Any) -> None:
        """A fail-closed question. ``reason`` is a short code, never free text."""
        if not _REASON_RE.fullmatch(reason or ""):
            raise ValueError("reason must be a short snake_case code")
        with self._lock:
            self._failed.append({
                "question_id": question_id,
                "reason": reason,
                "landable": int(landable),
                "seconds": round(float(seconds), 3),
                **extra,
            })

    def report(self, *, landed_turns: int) -> dict:
        with self._lock:
            stages = {
                name: {
                    "calls": int(calls),
                    "seconds": round(secs, 3),
                    "ms_per_landed_turn": round(secs / max(landed_turns, 1) * 1000.0, 2),
                }
                for name, (calls, secs) in sorted(self._stages.items())
            }
            questions = list(self._questions)
            failed = list(self._failed)
        wall = sum(q["seconds"] for q in questions)
        return {
            "landed_turns": int(landed_turns),
            "question_wall_seconds": round(wall, 3),
            "ms_per_landed_turn": round(wall / max(landed_turns, 1) * 1000.0, 1),
            "stages": stages,
            "questions": questions,
            "failed_count": len(failed),
            "failed_questions": failed,
            "note": self.NOTE,
        }


_PROVIDER_STAGES = (
    ("_awrite_turn", "turn_write_total"),
    ("_resolve_previous_turn", "previous_turn_lookup"),
    ("_reception_stage", "reception_claims"),
    ("_enqueue_extraction_jobs", "extraction_job_enqueue"),
    ("_link_turn_flower", "graph_flower"),
    ("_stamp_drain", "drain_stamp"),
    ("_settle_outbox", "outbox_settle"),
)
_STORE_STAGES = (
    ("outbox_add", "outbox_add"),
    ("insert_turn", "insert_turn"),
    ("fetch_noun_labels_for_slugs", "noun_label_lookup"),
    ("write_noun_passports", "noun_passports"),
    ("upsert_mentions_chain", "mentions_chain"),
)


def install_ingest_profiler(provider: Any, profiler: StageProfiler) -> None:
    """Wrap the write-path stages on this provider instance. Idempotent."""
    for attr, stage in _PROVIDER_STAGES:
        profiler.wrap_async(provider, attr, stage)
    store = getattr(provider, "store", None)
    if store is not None:
        for attr, stage in _STORE_STAGES:
            profiler.wrap_async(store, attr, stage)
    emb = getattr(provider, "embedder", None)
    if emb is not None:
        profiler.wrap_async(emb, "embed_text", "embed_single", group="embed")
        profiler.wrap_async(emb, "embed_texts", "embed_batch", group="embed")
    from hermes_memory import extraction_worker

    profiler.wrap_async(extraction_worker, "run_extraction_once", "extraction_iteration",
                        only_if=bool)


# -- extraction drain gate ------------------------------------------------------


class ExtractionDrainTimeout(RuntimeError):
    """Fail-closed extraction gate. ``reason`` is ``extraction_timeout`` or ``extraction_stuck``."""

    def __init__(self, counts: dict, reason: str = "extraction_timeout"):
        self.counts = dict(counts)
        self.reason = reason
        detail = " ".join(f"{k}={v}" for k, v in sorted(self.counts.items()))
        super().__init__(f"extraction drain timeout: reason={reason} {detail}")


async def extraction_backlog(conn: Any, owner: str) -> dict:
    row = await conn.fetchrow(EXTRACTION_BACKLOG_SQL, owner, JOB_MAX_ATTEMPTS)
    missing = await conn.fetchval(CLAIMS_MISSING_VEC_SQL, owner)
    return {
        "pending_jobs": int(row["pending_jobs"]),
        "parked_jobs": int(row["parked_jobs"]),
        "claims_missing_vec": int(missing),
    }


async def wait_for_extraction_drain(
    counts: Callable[[], Awaitable[dict]],
    *,
    max_wait_s: float = 1800.0,
    poll_s: float = 1.0,
    stuck_after_s: Optional[float] = 60.0,
    sleep: Optional[Callable[[float], Awaitable[Any]]] = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Return the counts once nothing is pending and every fact has a vector.

    Fail closed in two ways. ``extraction_timeout``: still not drained at
    ``max_wait_s``. ``extraction_stuck``: no live job remains and the counts have not
    changed for ``stuck_after_s``, so nothing can still write the missing vectors
    (a job whose live embed returned None is marked done with its claim unembedded).
    """
    import asyncio

    nap = sleep or asyncio.sleep
    t0 = clock()
    last: dict = {}
    unchanged_since: Optional[float] = None
    prev: Optional[dict] = None
    while True:
        last = await counts()
        if last["pending_jobs"] == 0 and last["claims_missing_vec"] == 0:
            return last
        now = clock()
        if last["pending_jobs"] == 0 and last == prev:
            if unchanged_since is None:
                unchanged_since = now
            if stuck_after_s is not None and now - unchanged_since >= stuck_after_s:
                raise ExtractionDrainTimeout(last, "extraction_stuck")
        else:
            unchanged_since = now if last["pending_jobs"] == 0 else None
        prev = dict(last)
        if now - t0 >= max_wait_s:
            raise ExtractionDrainTimeout(last, "extraction_timeout")
        await nap(poll_s)


# -- write queue and resume reconciliation ------------------------------------


class QueueNotIdle(RuntimeError):
    """The provider write queue still had unfinished items at the deadline."""


async def await_queue_idle(queue: Any, *, timeout_s: float) -> None:
    """Wait until every queued write called task_done (turn fully processed).

    A turn's ``conversations`` row lands before its reception stage and its
    extraction job enqueue, so the row count alone can pass too early.
    """
    import asyncio

    try:
        await asyncio.wait_for(queue.join(), timeout=timeout_s)
    except asyncio.TimeoutError as exc:
        raise QueueNotIdle(f"write queue not idle after {timeout_s}s "
                           f"({queue.qsize()} queued)") from exc


def reconcile_done(done: Dict[str, dict], landed_by_owner: Dict[str, int],
                   backlog_by_owner: Dict[str, dict]) -> List[str]:
    """Question ids whose checkpoint no longer matches the database.

    With ``synchronous_commit = off`` a database crash can drop commits that
    the JSON checkpoint already recorded. Those questions are re-ingested.
    """
    stale: List[str] = []
    for qid, meta in sorted(done.items()):
        owner = meta.get("owner")
        expected = meta.get("owner_landed_count")
        if expected is not None and int(landed_by_owner.get(owner, 0)) != int(expected):
            stale.append(qid)
            continue
        b = backlog_by_owner.get(owner)
        if b and (b.get("pending_jobs") or b.get("claims_missing_vec")):
            stale.append(qid)
    return stale
