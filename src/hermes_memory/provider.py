"""hermes_memory.provider — HybridAgeMemoryProvider(MemoryProvider).

Port of the production-proven plugin (~/.hermes/plugins/hybrid-age/provider.py)
to the packaged provider layout, per docs/plans/v0.1.md §3.1.

Contract highlights (Session/Turn flower + extract_nouns + SQL mentions):
- name = "hybrid-age"
- is_available(): no network — config resolvable + driver importable
- initialize(session_id, **kwargs): skip writes unless agent_context == "primary"
- prefetch(): sync, never raises, fenced block <= 1200 tokens, <2s warm
- sync_turn(): enqueue-only; asyncio.Queue(maxsize=256) with drop counting
- Drain records WriteOutcome on LEDGER (process-local; not Postgres)
- on_memory_write(action, target, content, metadata=None): exact kwarg
- get_config_schema() / save_config() power `hermes memory setup`
- shutdown(): drain queue <= 5s, close pool
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import logging
import os
import random
import re
import socket
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence

try:
    from agent.memory_provider import MemoryProvider
except ImportError:  # running outside the Hermes runtime (tests, CI)
    MemoryProvider = object  # type: ignore[assignment,misc]

from . import extraction_worker
from .about_concepts import (  # noqa: F401 — re-export for existing tests
    SNAP_COSINE,
    _extract_concepts,
    _slug,
    is_one_word_concept,
    should_purge_concept,
)
from .config import CONFIG_SCHEMA_FIELDS, HybridAgeConfig, load_config, resolve_agent_identity
from .embed import Embedder, get_shared_embedder, vec_to_literal
from .extract_model_client import OpenAIChatModelExtractor
from .reception import ReceptionStore
from .schema_guard import apply_pending_migrations
from .session_kind import classify_session_kind
from .store import Store, clamp_hnsw_ef_search
from .turn_filter import _is_noise
from .write_outcome import DRAIN_COMPLETE, LEDGER, Kind, Stage, WriteOutcome

logger = logging.getLogger("hybrid_age")

SECRET_RE = re.compile(r"api[_-]?key|secret|password|BEGIN PRIVATE", re.I)

SHUTDOWN_DRAIN_S = 5.0
OUTBOX_ADD_TIMEOUT_S = 2.0
OUTBOX_REPLAY_INTERVAL_S = 30.0
# Hung-load cap for the in-flight ONNX session. Not the expected startup cost:
# a cached nomic session finishes well under this, and the load overlaps DB init.
# A short fail-open (the old 4s embed warmup) let initialize return while the
# session was still constructing, so the first prefetch paid that cost inside
# prefetch_timeout_s and came back empty.
EMBED_WARMUP_JOIN_S = 15.0


def _is_missing_embed_version_schema(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if "undefinedcolumn" in name:
        return True
    return "embed_model" in msg or "embed_dim" in msg


def _work_event_hmac_key() -> Optional[bytes]:
    """Spec 5 T5.1: the per-install key for work_event.content_hash --
    delegates to hmac_keys.py, the shared module (provider.py already
    imports extraction_worker.py, so the key readers live in a leaf
    module neither needs to import the other to reach)."""
    from .hmac_keys import work_event_hmac_key
    return work_event_hmac_key()


def _extract_work_op_id(session_id: str, first_span_id: int, last_span_id: int) -> str:
    """Spec 5 T5.2: deterministic from the session's current span range,
    not from wall-clock or a random id. Calling on_session_end twice with
    no new spans durable in between (a retry, a double callback) yields
    the identical op id, so job_add's ON CONFLICT (owner, kind, op_id) DO
    NOTHING makes the second enqueue a silent no-op -- exactly one
    extract_work job per distinct range. A session that is later resumed
    with new spans gets a NEW range and therefore a new op id, so this is
    not a permanent one-shot-ever lock on the session_id."""
    return f"extract_work:{session_id}:{first_span_id}-{last_span_id}"


def _extract_work_payload(owner: str, session_id: str, first_span_id: int,
                           last_span_id: int) -> Dict[str, Any]:
    """Ids only, no text -- per the spec's own payload contract for this job."""
    return {
        "owner": owner, "session_id": session_id,
        "first_span_id": first_span_id, "last_span_id": last_span_id,
    }


class HybridAgeMemoryProvider(MemoryProvider):
    # Optional shadow-retrieval hook: async (query, vector_ids, latency_ms) -> None.
    # None in the default mode; prefetch only schedules it after the string is built.
    _shadow_hook = None

    def __init__(self, config: Optional[HybridAgeConfig] = None) -> None:
        self.config = config or load_config()
        self.pool = None
        self.store: Optional[Store] = None
        self.embedder: Optional[Embedder] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._drain_task: Optional[asyncio.Task] = None
        self._initialized = False
        self._shadow_hook = None
        self._shadow_enabled = False
        self._shadow_busy = False
        self._session_id = ""
        self._agent_identity = ""
        self._write_queue: Optional[asyncio.Queue] = None
        self._dropped_writes = 0
        self._outbox_owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._outbox_task: Optional[asyncio.Task] = None
        # Own task, separate from prefetch and the write drain (spec §5.2).
        self._extraction_task: Optional[asyncio.Task] = None
        # Optional `model(turn, context) -> dict`; without it only the rules tier runs.
        self._extraction_model: Optional[Callable[[str, Sequence[str]], Any]] = None
        self._primary_context = True  # writes allowed until told otherwise
        # Session context — rolling window of recent topics/turns for query enrichment
        self._recent_topics: List[str] = []
        self._recent_turns: List[str] = []
        self._max_topics = 8
        self._max_turns = 6
        self._last_recall_count = 0
        self._unavailable_reason = ""
        self._last_turn_id: Dict[str, int] = {}
        self._session_end_callbacks = 0
        # Timeout is not an empty recall: same "" return, different marker.
        self.prefetch_timeouts = 0
        self.last_prefetch_outcome = ""
        self.warmup_timing: Dict[str, float] = {}
        self._embed_warm_task: Optional[asyncio.Task] = None
        self._warmup_vec: Optional[list] = None
        self._warmup_embed_s = 0.0

    # -- identity -------------------------------------------------------------

    @property
    def name(self) -> str:
        return "hybrid-age"

    def unavailable_reason(self) -> str:
        return self._unavailable_reason

    def is_available(self) -> bool:
        """No network calls: config resolvable + drivers importable."""
        try:
            import asyncpg  # noqa: F401
            from openai import AsyncOpenAI  # noqa: F401
        except ImportError as exc:
            self._unavailable_reason = f"missing dependency: {exc.name}; pip install hermes-memory"
            return False
        cfg = self.config or load_config()
        if not cfg.dsn:
            self._unavailable_reason = (
                f"no DSN: set {cfg.dsn_env} in the environment or ~/.hermes/.env"
            )
            return False
        self._unavailable_reason = ""
        return True

    # -- lifecycle --------------------------------------------------------------

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        self.config = self.config or load_config()
        ctx = kwargs.get("agent_context")
        self._primary_context = ctx in (None, "primary")

        self._session_id = session_id or "default"
        self._agent_identity = resolve_agent_identity(self.config.memory_scope, kwargs)

        # Idempotent: if already initialized, just refresh session state.
        if self._initialized:
            logger.info(
                "hybrid-age initialize called again; reusing existing loop/pool "
                "(session=%s identity=%s primary=%s)",
                self._session_id, self._agent_identity, self._primary_context,
            )
            return

        try:
            # Dedicated loop thread; methods are called synchronously from turn threads.
            self._loop = asyncio.new_event_loop()
            self._write_queue = asyncio.Queue(maxsize=self.config.queue_maxsize)
            self._drain_task = None
            self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
            self._thread.start()
            self.embedder = get_shared_embedder(
                url=self.config.embed_url,
                model=self.config.embed_model,
                dim=self.config.embed_dim,
            )

            try:
                try:
                    # Schedule the ONNX load before DB init so the two overlap.
                    self._run(self._astart_embed_warm(), timeout=1.0)
                except Exception:
                    logger.warning(
                        "hybrid-age embed warmup schedule failed", exc_info=True
                    )
                self._run(self._ainit(), timeout=8.0)
            except Exception as exc:
                logger.warning("hybrid-age init incomplete: %s", exc, exc_info=True)
                self._abandon_incomplete_init()
                return
            try:
                self._run(self._awarm_prefetch(), timeout=EMBED_WARMUP_JOIN_S)
            except Exception as exc:
                logger.warning(
                    "hybrid-age prefetch warmup failed: %s", exc, exc_info=True
                )

            self._initialized = True
            logger.info(
                "hybrid-age initialized session=%s identity=%s primary=%s",
                self._session_id, self._agent_identity, self._primary_context,
            )
        except BaseException:
            self._abandon_incomplete_init()
            raise

    def _abandon_incomplete_init(self) -> None:
        """Undo a failed initialize() so a later call can retry. Does not raise."""
        self._initialized = False
        self.store = None
        task = getattr(self, "_embed_warm_task", None)
        if (
            task is not None
            and self._loop is not None
            and self._loop.is_running()
            and not task.done()
        ):
            try:
                self._loop.call_soon_threadsafe(task.cancel)
            except Exception:
                logger.debug(
                    "embed warmup cancel after incomplete init failed", exc_info=True
                )
        self._embed_warm_task = None
        if self.pool is not None and self._loop is not None and self._loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(
                    self._pool_close(), self._loop
                ).result(timeout=1.0)
            except Exception:
                logger.warning("pool close after incomplete init failed", exc_info=True)
        self.pool = None
        self._write_queue = None
        self._drain_task = None
        loop = self._loop
        thread = self._thread
        self._loop = None
        self._thread = None
        if loop is not None:
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                logger.debug("loop stop after incomplete init failed", exc_info=True)
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self.embedder = None

    async def _ainit(self) -> None:
        import asyncpg

        # Resolve the masked default DSN ({pg_password} / legacy ***) from
        # the environment so a bare default config still connects locally.
        dsn = self.config.dsn
        if '{pg_password}' in dsn or '***' in dsn:
            dsn = dsn.replace('{pg_password}', os.environ.get('HERMES_PG_PASSWORD', ''))
            dsn = dsn.replace('***', os.environ.get('HERMES_PG_PASSWORD', ''))
        await asyncio.to_thread(apply_pending_migrations, dsn)
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
        self.pool = pool  # assign before await points so failure paths can close it
        self.store = Store(
            pool,
            graph_name=self.config.graph,
            embed_model=self.config.embed_model,
            embed_dim=self.config.embed_dim,
            hnsw_ef_search=int(getattr(self.config, "hnsw_ef_search", 100)),
        )
        await self.store.require_schema_head()
        self._shadow_hook = None
        self._shadow_enabled = False
        self._shadow_busy = False
        if self.config.retrieval_mode == "shadow" and self.config.shadow_sample_rate > 0:
            secret_hex = os.environ.get("HYBRID_AGE_SHADOW_HMAC_KEY", "")
            try:
                shadow_secret = bytes.fromhex(secret_hex)
            except ValueError:
                shadow_secret = b""
            if len(shadow_secret) < 32:
                logger.warning(
                    "shadow retrieval disabled: HYBRID_AGE_SHADOW_HMAC_KEY is missing or invalid"
                )
            else:
                async def record_hybrid_shadow(
                    query: str, vector_ids: list, latency_ms: dict,
                    vec_literal: str, vector_seeds: list[dict], owner: str,
                ) -> None:
                    if self._shadow_busy:
                        logger.debug("shadow retrieval skipped: prior comparison still running")
                        return
                    self._shadow_busy = True
                    try:
                        from .retrieve_hybrid import retrieve_hybrid
                        from .shadow import query_key, record_shadow

                        result = await retrieve_hybrid(
                            self.store, owner, query, vec_literal, vector_seeds,
                        )
                        async with pool.acquire() as conn:
                            await record_shadow(
                                conn,
                                owner,
                                query_key(shadow_secret, query),
                                vector_ids,
                                result["ids"],
                                {**latency_ms, **result["latency_ms"]},
                            )
                    finally:
                        self._shadow_busy = False

                self._shadow_hook = record_hybrid_shadow
                self._shadow_enabled = True
        extract_url = str(getattr(self.config, "extract_url", "") or "").strip()
        extract_model = str(getattr(self.config, "extract_model", "") or "").strip()
        extract_mode = str(getattr(self.config, "extract_mode", "rules_only"))
        if extract_mode == "rules_then_model" and extract_url and extract_model:
            from openai import AsyncOpenAI

            extract_key_env = str(getattr(self.config, "extract_key_env", "HYBRID_AGE_EXTRACT_KEY"))
            client = AsyncOpenAI(
                base_url=extract_url,
                api_key=os.environ.get(extract_key_env, "ollama"),
            )
            self._extraction_model = OpenAIChatModelExtractor(
                client,
                extract_model,
                timeout_s=float(getattr(self.config, "extract_timeout_s", 60.0)),
                ollama_keep_alive=(
                    "30m" if "11434" in extract_url.lower() or "ollama" in extract_url.lower()
                    else None
                ),
                schema_mode=str(getattr(self.config, "extract_model_schema", "json_object")),
            )
            logger.info("model extraction configured with model=%s", extract_model)
        elif extract_mode != "rules_then_model":
            self._extraction_model = None
            logger.info("model extraction disabled by extract_mode=rules_only")
        else:
            self._extraction_model = None
            missing = "URL and model" if not extract_url and not extract_model else (
                "model" if not extract_model else "URL"
            )
            logger.warning(
                "model extraction disabled; configure %s (HYBRID_AGE_EXTRACT_URL and "
                "HYBRID_AGE_EXTRACT_MODEL). New extract_model jobs will not be enqueued; "
                "any existing pending jobs remain queued",
                missing,
            )
        try:
            from .claims_migration import migrate_legacy_claims

            migrated = await migrate_legacy_claims(self.store)
            if not migrated.get("skipped"):
                logger.info("claims data migration applied: %s", migrated)
        except Exception:
            logger.warning("claims data migration failed; legacy claims stay provisional", exc_info=True)
        async with pool.acquire() as conn:
            await self.store.load_age(conn)
        # Reap reception overlays orphaned by a crash (claims_status='pending').
        # Bounded and guarded: a failed catch-up must never block the drain.
        try:
            reaped = await self.catch_up_reception(self.store, limit=200)
            if reaped:
                logger.info("reception catch-up reaped=%d", reaped)
        except Exception:
            logger.warning("reception catch-up failed", exc_info=True)
        # Strong reference so the drain loop is never garbage-collected mid-flight.
        self._drain_task = asyncio.create_task(self._awrite_drain())
        self._outbox_task = asyncio.create_task(self._outbox_replay_loop())
        self._extraction_task = asyncio.create_task(extraction_worker.extraction_loop(self))

    # -- turn capture (non-blocking enqueue) --------------------------------------

    def sync_turn(
        self,
        user_content: str,
        assistant_content: str,
        *,
        session_id: str = "",
        messages: Any = None,
        captured_at: str | None = None,
    ) -> None:
        sid = session_id or self._session_id or "default"
        config = getattr(self, "config", None)
        work_capture_on = bool(getattr(config, "work_capture", False))
        for role, content in (("user", user_content), ("assistant", assistant_content)):
            if not content or _is_noise(content, role=role):
                continue
            item = {
                "type": "turn",
                "session_id": sid,
                "agent_identity": self._agent_identity,
                "role": role,
                "content": content[:8000],
                "previous_conversation_id": self._last_turn_id.get(sid),
            }
            if captured_at:
                # Benchmark / replay callers stamp event time explicitly so
                # temporal retrieval sees haystack dates, not ingest wall clock.
                item["captured_at"] = captured_at
            if work_capture_on and messages is not None and role == "assistant":
                # T5.1: only the assistant item's write triggers work-event
                # capture (see _capture_work_events), and only when the
                # feature is actually on -- otherwise this reference would
                # sit in the write queue for no reason on every turn of
                # every session, flag or not.
                item["messages"] = messages
            self._enqueue_write(item)
        self._track_turn(user_content, assistant_content)

    def on_memory_write(
        self,
        action: str,
        target: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Mirror built-in memory() writes to memory_entries. Non-blocking."""
        if target not in ("memory", "user"):
            return
        if action not in ("add", "replace", "remove"):
            return
        meta = dict(metadata or {})
        meta.setdefault("session_id", self._session_id)
        # C: auto-enrich librarian taxonomy so direct memory() writes never
        # violate the Data Taxonomy contract (doc_type/file_path/hash/
        # language/indexed_at). See issue #17: direct writes via the memory
        # tool previously persisted only {task_id, platform, ...} and left
        # hash/doc_type NULL, creating false-positive drift and zero bridge
        # rows. File-backed docs (via ingest) already carry file_path; user
        # prefs lack it and should default to user_preference.
        if not meta.get("hash"):
            meta["hash"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if not meta.get("doc_type"):
            meta["doc_type"] = (
                "user_preference" if not meta.get("file_path") else "api_reference"
            )
        if not meta.get("language"):
            meta["language"] = "Text"
        if not meta.get("indexed_at"):
            meta["indexed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._enqueue_write({
            "type": "memory",
            "agent_identity": self._agent_identity,
            "action": action,
            "target": target,
            "content": content,
            "metadata": meta,
        })

    def _enqueue_write(self, item: dict) -> None:
        if not self._primary_context:
            return
        if self._loop is None or self._write_queue is None:
            return
        # Captured once, here: the op_id makes every later write of this item
        # idempotent in the database, and captured_at is the turn's event time.
        item.setdefault("op_id", uuid.uuid4().hex)
        item.setdefault("captured_at", datetime.datetime.now(datetime.timezone.utc).isoformat())
        self._record_outbox(item)
        try:
            fut = asyncio.run_coroutine_threadsafe(self._put_nowait(item), self._loop)

            def _done(f) -> None:
                try:
                    f.result()
                except asyncio.QueueFull:
                    if item.get("_outbox_id") is not None:
                        # Durable: hand the row back so replay writes it later.
                        self._defer_outbox(item["_outbox_id"], item["_fence"], "queue full")
                        logger.info("hybrid-age write queue full; deferred outbox id=%s", item["_outbox_id"])
                        return
                    self._dropped_writes += 1
                    LEDGER.record(
                        WriteOutcome(
                            Stage.ENQUEUE,
                            Kind.DROPPED,
                            session_id=str(item.get("session_id") or ""),
                        )
                    )
                    logger.warning("hybrid-age write queue full (dropped=%d)", self._dropped_writes)
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.warning("enqueue failed (callback)", exc_info=True)

            fut.add_done_callback(_done)
            # wait briefly for immediate QueueFull; TimeoutError means still
            # in flight — _done will handle a late QueueFull so we don't
            # miscount or block the turn thread (Copilot 3868002159 + Codex P2).
            fut.result(0.05)
        except asyncio.TimeoutError:
            logger.debug("enqueue in flight (queue not full)")
        except Exception:
            logger.warning("enqueue failed", exc_info=True)

    async def _put_nowait(self, item: dict) -> None:
        assert self._write_queue is not None
        self._write_queue.put_nowait(item)

    # -- durable outbox (V16) -------------------------------------------------------

    def _record_outbox(self, item: dict) -> None:
        """Persist the write before queuing it. Called on Hermes's threads, never on
        the provider loop. If the database is unreachable the write stays in memory
        only (previous behavior) and the failure is logged."""
        store = self.store
        if store is None or not hasattr(store, "outbox_add"):
            return
        payload = {k: v for k, v in item.items() if not str(k).startswith("_")}
        owner = item.get("agent_identity") or self._agent_identity or "default"
        try:
            recorded = self._run(
                store.outbox_add(owner, payload, self._outbox_owner, item["op_id"]),
                timeout=OUTBOX_ADD_TIMEOUT_S,
            )
        except Exception:
            # A timed-out record may still commit later. That is safe: the row carries
            # this item's op_id, so its replay lands on the same conversation row.
            logger.warning("outbox record failed; write kept in memory only", exc_info=True)
            return
        if recorded is not None:
            item["_outbox_id"], item["_fence"] = recorded

    def _defer_outbox(self, outbox_id: int, fence: int, reason: str) -> None:
        store, loop = self.store, self._loop
        if store is None or loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(store.outbox_unclaim(outbox_id, fence, reason), loop)
        except Exception:
            logger.warning("outbox defer failed", exc_info=True)

    async def _settle_outbox(self, item: dict) -> None:
        """Delete the outbox row once the write landed; otherwise hand it back."""
        outbox_id = item.get("_outbox_id")
        if outbox_id is None or self.store is None:
            return
        fence = int(item.get("_fence") or 0)
        try:
            # Fenced: if this worker's lease expired and another claimed the row, these
            # are no-ops; the other worker settles it (its write is idempotent by op_id).
            if item.get("_persisted"):
                await self.store.outbox_done(outbox_id, fence)
            else:
                await self.store.outbox_unclaim(outbox_id, fence, "write not persisted")
        except Exception:
            logger.warning("outbox settle failed id=%s", outbox_id, exc_info=True)

    async def _replay_outbox(self, limit: int = 200) -> int:
        """Queue rows left by a full queue, a shutdown, or a crash."""
        store, q = self.store, self._write_queue
        if store is None or q is None or not hasattr(store, "outbox_claim_stale"):
            return 0
        free = max(0, q.maxsize - q.qsize() if q.maxsize else limit)
        if free == 0:
            return 0
        rows = await store.outbox_claim_stale(self._outbox_owner, min(limit, free))
        queued = 0
        for outbox_id, fence, payload in rows:
            payload["_outbox_id"], payload["_fence"], payload["_replayed"] = outbox_id, fence, True
            try:
                q.put_nowait(payload)
                queued += 1
            except asyncio.QueueFull:
                await store.outbox_unclaim(outbox_id, fence, "queue full on replay")
        if queued:
            logger.info("hybrid-age outbox replay queued=%d", queued)
        return queued

    async def _outbox_replay_loop(self) -> None:
        while True:
            try:
                await self._replay_outbox()
            except Exception:
                logger.warning("outbox replay failed", exc_info=True)
            await asyncio.sleep(OUTBOX_REPLAY_INTERVAL_S)

    async def _awrite_drain(self) -> None:
        q = self._write_queue
        assert q is not None
        while True:
            item = await q.get()
            if item is None:
                break
            try:
                await self._awrite_item(item)
                await self._settle_outbox(item)
            except Exception as exc:
                await self._settle_outbox(item)
                if not item.get("_ledger_failed"):
                    stage = (
                        Stage.MEMORY_SQL if item.get("type") == "memory" else Stage.SQL_TURN
                    )
                    LEDGER.record(
                        WriteOutcome(
                            stage,
                            Kind.FAILED,
                            session_id=str(item.get("session_id") or ""),
                        ),
                        exc=exc,
                    )
                    item["_ledger_failed"] = True
                logger.warning("write item failed", exc_info=True)
            finally:
                q.task_done()

    async def _awrite_item(self, item: dict) -> None:
        store = self.store
        embedder = self.embedder
        if store is None or embedder is None:
            return

        if item["type"] == "turn":
            try:
                await self._awrite_turn(store, embedder, item)
            except Exception as exc:
                if not item.get("_ledger_failed"):
                    LEDGER.record(
                        WriteOutcome(
                            Stage.SQL_TURN,
                            Kind.FAILED,
                            session_id=str(item.get("session_id") or ""),
                        ),
                        exc=exc,
                    )
                    item["_ledger_failed"] = True
                logger.warning("turn write failed", exc_info=True)
            return

        embed_exc: BaseException | None = None
        try:
            vec = await embedder.embed_text(item["content"])
        except Exception as exc:
            logger.warning("memory embed failed", exc_info=True)
            vec = None
            embed_exc = exc
        if vec is None:
            LEDGER.record(
                WriteOutcome(
                    Stage.EMBED,
                    Kind.EMBED_NULL,
                    session_id=str(item.get("session_id") or ""),
                ),
                exc=embed_exc,
            )
        vec_literal = vec_to_literal(vec) if vec else None

        if item["type"] == "memory":
            action = item["action"]
            target = item["target"]
            content = item["content"]
            metadata = item.get("metadata") or {}
            agent_identity = item.get("agent_identity") or self._agent_identity
            try:
                if action == "add":
                    await store.upsert_memory_entry(
                        agent_identity, target, content, vec_literal, metadata,
                    )
                elif action == "replace":
                    old_text = metadata.get("old_text") or metadata.get("replaces")
                    if old_text:
                        await store.replace_memory_entries(
                            agent_identity, target, old_text,
                            content, vec_literal, metadata,
                        )
                    else:
                        await store.upsert_memory_entry(
                            agent_identity, target, content, vec_literal, metadata,
                        )
                elif action == "remove":
                    await store.remove_memory_entries(
                        agent_identity, target, content,
                    )
                item["_persisted"] = True
            except Exception as exc:
                LEDGER.record(
                    WriteOutcome(
                        Stage.MEMORY_SQL,
                        Kind.FAILED,
                        session_id=str(item.get("session_id") or ""),
                    ),
                    exc=exc,
                )
                item["_ledger_failed"] = True
                logger.warning("memory write failed", exc_info=True)

    async def _reception_stage(
        self, store: ReceptionStore, conv_id: int, session_id: str, role: str, content: str
    ) -> str:
        """Alias-on-write, user-span claims, uptake, and repair retraction.

        Never raises (caller guards too). Returns the claims_status stamp:
        ready|none. Assistant spans yield no claims here; model speech is
        evidence only through extraction jobs (Phase 2).
        """
        from .reception import (
            classify_repair,
            extract_alias_equations,
            extract_assertions,
            extract_self_assertions,
            is_deictic_repair,
        )
        from .turn_filter import segment_turn

        async def _stamp(status: str) -> str:
            try:
                await store.stamp_claims_status(conv_id, status)
            except Exception:
                logger.warning("claims_status stamp failed", exc_info=True)
            return status

        if role != "user" or not (content or "").strip():
            return await _stamp("none")
        segments = segment_turn(content)
        authored = "".join(
            content[seg.start:seg.end] for seg in segments if seg.kind == "authored"
        )
        wrote = False
        for surface, canon in extract_alias_equations(authored):
            try:
                if await store.record_alias_equation(conv_id, canon, surface):
                    wrote = True
            except Exception:
                logger.warning("alias write failed", exc_info=True)
        prior: dict | None = None
        try:
            prior = await store.previous_turn(session_id, conv_id, role="assistant")
        except Exception:
            logger.warning("previous turn lookup failed", exc_info=True)
        verdict = (
            classify_repair(str(prior.get("content") or ""), authored)
            if prior is not None
            else "unknown"
        )
        if prior is not None:
            try:
                await store.write_uptake(int(prior["id"]), conv_id, verdict)
                wrote = True
            except Exception:
                logger.warning("uptake write failed", exc_info=True)
        parsed: list[dict] = []
        try:
            for seg in segments:
                if seg.kind == "code":
                    continue
                piece = content[seg.start:seg.end]
                claims = extract_assertions(piece)
                if seg.kind == "authored":
                    # SPEC2: extract_self_assertions after extract_assertions (authored only)
                    claims.extend(extract_self_assertions(piece))
                if not claims:
                    continue
                extra: dict[str, object] = {"seg_start": seg.start, "seg_end": seg.end}
                if seg.kind == "authored":
                    parsed.extend(claims)
                else:
                    extra["speaker"] = "document"
                    extra["extractor"] = "rules_document"
                if await store.record_rule_claims(conv_id, claims, **extra):
                    wrote = True
        except Exception:
            logger.warning("claim write failed", exc_info=True)
        if prior is not None and verdict == "repaired":
            try:
                deictic = not parsed and is_deictic_repair(authored)
                if await store.record_repair(
                    int(prior["id"]), conv_id, deictic=deictic, new_claims=parsed
                ):
                    wrote = True
            except Exception:
                logger.warning("retract failed", exc_info=True)
        return await _stamp("ready" if wrote else "none")

    async def catch_up_reception(self, store: ReceptionStore, limit: int = 200) -> int:
        """Reap spans left 'pending' by a crash between insert and stage."""
        try:
            rows = await store.fetch_pending_reception(limit)
        except Exception:
            logger.warning("reception catch-up lookup failed", exc_info=True)
            return 0
        done = 0
        for r in rows:
            try:
                await self._reception_stage(
                    store, int(r["id"]), str(r["session_id"]),
                    str(r.get("role") or "user"), str(r.get("content") or ""),
                )
            except Exception:
                logger.warning("reception catch-up item failed", exc_info=True)
                continue
            done += 1
        return done

    async def _resolve_previous_turn(self, store: Any, item: dict, session_id: str,
                                     owner: str | None) -> int | None:
        """The turn that preceded this one in time.

        Live items arrive in capture order, so the in-memory value is right for them.
        A replayed item may be older than turns already written, so it uses its own
        capture time: the latest stored turn captured before it.
        """
        if not item.get("_replayed"):
            prev = self._last_turn_id.get(session_id)
            if prev is not None:
                return prev
        lookup = getattr(store, "previous_turn_before", None)
        captured_at = item.get("captured_at")
        if not callable(lookup) or not owner or not captured_at:
            return None
        try:
            return await lookup(owner, session_id, captured_at)
        except Exception:
            logger.warning("previous turn lookup failed", exc_info=True)
            return None

    async def _enqueue_extraction_jobs(self, store: Any, conv_id: int, item: dict) -> None:
        """Enqueue id-only extraction jobs for a newly inserted turn. Never raises."""
        job_add = getattr(store, "job_add", None)
        if not callable(job_add):
            return
        try:
            from .extraction_jobs import job_specs

            owner = item.get("agent_identity") or self._agent_identity
            event_time = item.get("captured_at")
            if isinstance(event_time, str):
                event_time = datetime.datetime.fromisoformat(event_time.replace("Z", "+00:00"))
            for kind, op_id, payload in job_specs(int(conv_id)):
                await job_add(
                    owner, kind, op_id, payload,
                    session_id=item.get("session_id"),
                    event_time=event_time,
                    priority=0,
                )
        except Exception:
            logger.warning("extraction job enqueue failed", exc_info=True)
            return

        config = getattr(self, "config", None)
        role = item.get("role", "user")
        extract_assistant = bool(getattr(config, "extract_assistant_replies", False))
        if (
            getattr(config, "extract_mode", "rules_only") != "rules_then_model"
            or not str(getattr(config, "extract_url", "") or "").strip()
            or not str(getattr(config, "extract_model", "") or "").strip()
            or (role != "user" and not (role == "assistant" and extract_assistant))
        ):
            return
        add_batch = getattr(store, "job_add_model_batch", None)
        if not callable(add_batch):
            logger.error("model extraction batch storage is unavailable")
            return
        try:
            content = str(item.get("content") or "")
            session_id = str(item.get("session_id") or self._session_id or "default")
            if role == "assistant":
                # Spec 4 T4.1: assistant replies skip should_enqueue_model
                # (that filter's first-person/self-assertion heuristics are
                # written for user text; speaker-aware filtering for
                # assistant text is T4.2/T4.3). Still skip trivial noise.
                if not content.strip() or _is_noise(content, role="assistant"):
                    return
                add_batch_paired = getattr(store, "job_add_model_batch_paired", None)
                paired_user_id = item.get("previous_conversation_id")
                if paired_user_id and callable(add_batch_paired):
                    await add_batch_paired(
                        owner, session_id, int(conv_id),
                        paired_with=int(paired_user_id), event_time=event_time,
                    )
                else:
                    # No known paired user turn (its user turn was dropped as
                    # noise, so there is no previous_conversation_id) -- start
                    # a standalone batch. Never fall back to
                    # job_add_model_batch's append-to-latest-pending
                    # heuristic here: that could silently attach this orphan
                    # to a different, unrelated user turn's batch.
                    add_standalone = getattr(store, "job_add_model_batch_standalone", None)
                    if callable(add_standalone):
                        await add_standalone(owner, session_id, int(conv_id), event_time=event_time)
                return

            from .extraction_jobs import should_enqueue_model

            recent_texts = []
            pool = getattr(store, "pool", None)
            if pool is not None and owner and session_id:
                async with pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT content FROM conversations WHERE agent_identity = $1 "
                        "AND session_id = $2 AND role = 'user' AND id <> $3 "
                        "ORDER BY ts DESC, id DESC LIMIT 20",
                        owner, session_id, int(conv_id),
                    )
                recent_texts = [row["content"] or "" for row in rows]
            if not should_enqueue_model(content, recent_texts):
                return
            await add_batch(owner, session_id, int(conv_id), event_time=event_time)
        except Exception:
            logger.warning("model extraction batch enqueue failed", exc_info=True)

    async def _capture_work_events(self, store: Any, conv_id: int, item: dict) -> None:
        """Spec 5 T5.1: capture tool-digest work_event rows from `messages`,
        once per sync_turn call (on the assistant item -- the pair is
        already both queued durably by the time this runs). Never raises,
        never stores raw tool output."""
        config = getattr(self, "config", None)
        if not bool(getattr(config, "work_capture", False)):
            return
        if item.get("role") != "assistant":
            return
        messages = item.get("messages")
        if not isinstance(messages, list) or not messages:
            return
        capture_batch = getattr(store, "work_event_capture_batch", None)
        if not callable(capture_batch):
            return
        try:
            from .work_capture import compute_work_events

            owner = item.get("agent_identity") or self._agent_identity
            session_id = str(item.get("session_id") or self._session_id or "default")
            events, skipped, reasons = compute_work_events(
                messages, owner=owner, session_id=session_id, span_id=int(conv_id),
                hmac_key=_work_event_hmac_key(),
            )
            if skipped:
                logger.info("work-event capture skipped %d occurrence(s): %s", skipped, reasons)
            if events:
                await capture_batch(events)
        except Exception:
            logger.warning("work-event capture failed", exc_info=True)

    async def _awrite_turn(self, store: Store, embedder: Embedder, item: dict) -> None:
        """Stages A–F. Never raises. B commits even if AGE / manifold fail."""
        from .extract_nouns import candidate_label_slugs, extract_nouns

        session_id = item.get("session_id") or ""
        content = item.get("content") or ""
        # Drain overwrites enqueue hint so the second item in one sync_turn
        # sees the first item's id. C reads only this field (no SQL lookup).
        item["previous_conversation_id"] = await self._resolve_previous_turn(
            store, item, session_id, item.get("agent_identity") or self._agent_identity)
        embed_exc: BaseException | None = None
        try:
            vec = await embedder.embed_text(content)
        except Exception as exc:
            logger.warning("turn embed failed", exc_info=True)
            vec = None
            embed_exc = exc
        if vec is None:
            LEDGER.record(
                WriteOutcome(
                    Stage.EMBED,
                    Kind.EMBED_NULL,
                    session_id=session_id,
                ),
                exc=embed_exc,
            )
        vec_literal = vec_to_literal(vec) if vec else None

        try:
            inserted_turn = await store.insert_turn(
                session_id, item.get("agent_identity") or self._agent_identity,
                item.get("role") or "user", content, vec_literal,
                metadata={
                    "kind": classify_session_kind(session_id),
                    **({"op_id": str(item["op_id"])} if item.get("op_id") else {}),
                },
                include_inserted=True,
                ts=item.get("captured_at"),
            )
        except Exception as exc:
            if _is_missing_embed_version_schema(exc):
                logger.error(
                    "insert_turn failed: schema missing embed_model/embed_dim "
                    "(apply V10 before the next live insert)",
                    exc_info=True,
                )
            else:
                logger.warning("insert_turn failed", exc_info=True)
            LEDGER.record(
                WriteOutcome(
                    Stage.SQL_TURN,
                    Kind.FAILED,
                    session_id=session_id,
                ),
                exc=exc,
            )
            item["_ledger_failed"] = True
            return
        if inserted_turn is None:
            LEDGER.record(
                WriteOutcome(
                    Stage.SQL_TURN,
                    Kind.FAILED,
                    session_id=session_id,
                    detail="insert_turn returned None",
                )
            )
            item["_ledger_failed"] = True
            return
        # The row exists (new or deduplicated): the outbox entry can be cleared.
        item["_persisted"] = True
        if isinstance(inserted_turn, tuple):
            conv_id, inserted_new = inserted_turn
        else:
            conv_id, inserted_new = int(inserted_turn), True
        if not inserted_new:
            return
        if not item.get("_replayed"):
            self._last_turn_id[session_id] = int(conv_id)
        degraded = False
        await self._stamp_drain(
            store,
            int(conv_id),
            Kind.EMBED_NULL.value if vec is None else DRAIN_COMPLETE,
        )

        # Reception stage (spans/claims/uptake): never raises, never blocks drain.
        try:
            await self._reception_stage(
                store, int(conv_id), session_id, item.get("role") or "user", content
            )
        except Exception:
            logger.warning("reception stage failed", exc_info=True)

        await self._enqueue_extraction_jobs(store, int(conv_id), item)
        await self._capture_work_events(store, int(conv_id), item)

        vertex_id = None
        try:
            vertex_id = await self._link_turn_flower(
                store, int(conv_id), session_id, content,
                item.get("previous_conversation_id"),
            )
        except Exception as exc:
            logger.warning("flower MERGE failed", exc_info=True)
            LEDGER.record(
                WriteOutcome(
                    Stage.FLOWER,
                    Kind.GRAPH_DEGRADED,
                    session_id=session_id,
                    turn_id=int(conv_id),
                ),
                exc=exc,
            )
            degraded = True
            await self._stamp_drain(
                store, int(conv_id), Kind.GRAPH_DEGRADED.value,
            )
            vertex_id = None

        try:
            existing = []
            try:
                candidate_slugs = candidate_label_slugs(content)
                if candidate_slugs:
                    existing = await store.fetch_noun_labels_for_slugs(candidate_slugs)
            except Exception:
                logger.warning("fetch_noun_labels_for_slugs failed", exc_info=True)
            mentions = extract_nouns(
                content,
                existing_labels=existing,
                synthetic_session=str(session_id).startswith("verify-c5"),
            )
            noun_ids: list[int] = []
            if mentions:
                noun_ids = await store.write_noun_passports(
                    mentions,
                    chunk_id=f"conv_{int(conv_id)}",
                    source="conversation",
                    vertex_id=vertex_id,
                    session_id=session_id,
                    turn_id=int(conv_id),
                    graph_name=store.graph_name,
                )
        except Exception as exc:
            logger.warning("noun/passport write failed", exc_info=True)
            LEDGER.record(
                WriteOutcome(
                    Stage.NOUNS,
                    Kind.GRAPH_DEGRADED,
                    session_id=session_id,
                    turn_id=int(conv_id),
                ),
                exc=exc,
            )
            await self._stamp_drain(
                store, int(conv_id), Kind.GRAPH_DEGRADED.value,
            )
            return

        if vec is None or not mentions or len(noun_ids) < 2:
            if not degraded:
                await self._stamp_drain(
                    store,
                    int(conv_id),
                    Kind.EMBED_NULL.value if vec is None else DRAIN_COMPLETE,
                )
            return
        try:
            pairs: list[tuple[int, int]] = []
            src_vecs: dict[int, list[float]] = {}
            confs: dict[tuple[int, int], float] = {}
            # Batched (not one embed_text() call per mention -- found via
            # the LongMemEval ingest-timing profile: this loop was ~67%
            # of total ingest wall time, ~4.6 embed calls per landed
            # turn-item, see docs/evals/longmemeval/ingest_timing_profile.json).
            labels = [mentions[i].label for i in range(len(noun_ids) - 1)]
            try:
                batch_vecs = await embedder.embed_texts(labels)
            except Exception:
                batch_vecs = [None] * len(labels)
            for i in range(len(noun_ids) - 1):
                src_id, tgt_id = noun_ids[i], noun_ids[i + 1]
                pairs.append((src_id, tgt_id))
                confs[(src_id, tgt_id)] = float(mentions[i].conf)
                src_vec = batch_vecs[i] if i < len(batch_vecs) else None
                if src_vec:
                    src_vecs[src_id] = src_vec
            if pairs:
                await store.upsert_mentions_chain(
                    pairs,
                    turn_id=int(conv_id),
                    turn_vec=vec,
                    src_vecs=src_vecs,
                    confs=confs,
                )
        except Exception as exc:
            logger.warning("mentions chain failed", exc_info=True)
            LEDGER.record(
                WriteOutcome(
                    Stage.MENTIONS,
                    Kind.GRAPH_DEGRADED,
                    session_id=session_id,
                    turn_id=int(conv_id),
                ),
                exc=exc,
            )
            await self._stamp_drain(
                store, int(conv_id), Kind.GRAPH_DEGRADED.value,
            )
            return
        if not degraded:
            await self._stamp_drain(store, int(conv_id), DRAIN_COMPLETE)

    async def _stamp_drain(self, store: Store, turn_id: int, status: str) -> None:
        """Persist C–F outcome. Must not raise; stamp failure is not L1 FAILED."""
        try:
            await store.set_drain_status(turn_id, status)
        except Exception:
            logger.warning("drain_status stamp failed", exc_info=True)

    async def _link_turn_flower(
        self,
        store: Store,
        conv_id: int,
        session_id: str,
        content: str,
        previous_conversation_id: Any,
    ) -> int | None:
        try:
            await store.ensure_flower_labels()
        except Exception:
            logger.warning("ensure_flower_labels failed", exc_info=True)
        turn_content = (content or "")[:200]
        turn_props = {
            "name": f"turn_{conv_id}",
            "session_id": session_id,
            "turn_id": int(conv_id),
            "content": turn_content,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        try:
            vids_turn = await store.merge_vertices_batched([("Turn", turn_props)])
            turn_vid_str = vids_turn[0] if vids_turn else None
            if not turn_vid_str:
                return None
            turn_vid = int(turn_vid_str)
        except Exception:
            logger.warning("Turn vertex merge failed", exc_info=True)
            return None
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        edges: list[tuple[str, int, int]] = []
        edge_props: dict[tuple[str, int, int], dict] = {}
        if session_id:
            try:
                sess_vids = await store.merge_vertices_batched(
                    [("Session", {
                        "name": session_id,
                        "kind": classify_session_kind(session_id),
                        "created_at": now_iso,
                    })]
                )
                sess_vid = int(sess_vids[0]) if sess_vids and sess_vids[0] else None
                if sess_vid:
                    edges.append(("IN_SESSION", turn_vid, sess_vid))
                    edge_props[("IN_SESSION", turn_vid, sess_vid)] = {
                        "weight": 1.0, "cosine": 1.0, "created_at": now_iso,
                    }
            except Exception:
                logger.warning("Session vertex merge failed", exc_info=True)
            prev_id = previous_conversation_id
            if prev_id:
                try:
                    prev_vids = await store.merge_vertices_batched(
                        [("Turn", {"name": f"turn_{int(prev_id)}"})]
                    )
                    prev_vid = int(prev_vids[0]) if prev_vids and prev_vids[0] else None
                    if prev_vid:
                        edges.append(("NEXT", prev_vid, turn_vid))
                        edge_props[("NEXT", prev_vid, turn_vid)] = {
                            "weight": 1.0, "cosine": 1.0, "created_at": now_iso,
                        }
                except Exception:
                    logger.warning("NEXT edge failed", exc_info=True)
        if edges:
            try:
                await store.merge_edges_batched(edges, edge_props=edge_props)
            except Exception:
                logger.warning("turn flower edge merge failed", exc_info=True)
        return turn_vid

    # -- prefetch ----------------------------------------------------------------

    def _mark_prefetch_timeout(self, query: str, *, hybrid: bool = False) -> None:
        """Log a timed-out prefetch and count it. The return value stays ""."""
        count = getattr(self, "prefetch_timeouts", 0) + 1
        self.prefetch_timeouts = count
        self.last_prefetch_outcome = "timeout"
        kind = "hybrid prefetch timeout" if hybrid else "prefetch timeout"
        logger.warning("%s query=%r timeouts=%s", kind, (query or "")[:80], count)

    async def _astart_embed_warm(self) -> None:
        """Queue the embedder load. Returns before the load finishes."""
        task = getattr(self, "_embed_warm_task", None)
        if task is None or task.done():
            self._embed_warm_task = asyncio.create_task(self._awarm_embedder())

    async def _awarm_embedder(self) -> None:
        t0 = time.perf_counter()
        vec = None
        try:
            if self.embedder is not None:
                vec = await self.embedder.embed_text("warmup", as_query=True)
                if vec is None:
                    logger.warning("hybrid-age embed warmup produced no vector")
        except Exception:
            logger.warning("hybrid-age embed warmup failed", exc_info=True)
        self._warmup_vec = vec
        self._warmup_embed_s = time.perf_counter() - t0

    async def _awarm_db(self) -> None:
        """Open a pool connection and run one vector probe before the first prefetch."""
        pool = self.pool
        if pool is not None and hasattr(pool, "acquire"):
            try:
                async with pool.acquire() as conn:
                    fetch = getattr(conn, "fetchval", None)
                    if callable(fetch):
                        await fetch("SELECT 1")
            except Exception:
                logger.warning("hybrid-age connection warmup failed", exc_info=True)
        vec = getattr(self, "_warmup_vec", None)
        store = self.store
        if vec and store is not None and hasattr(store, "vector_search"):
            try:
                await store.vector_search(
                    vec_to_literal(vec),
                    int(self.config.vector_k),
                    agent_identity=self._agent_identity or None,
                )
            except Exception:
                logger.warning("hybrid-age search warmup failed", exc_info=True)

    async def _awarm_prefetch(self) -> None:
        """Finish the in-flight embed load, then warm the connection and one search."""
        t0 = time.perf_counter()
        task = getattr(self, "_embed_warm_task", None)
        if task is None:
            task = asyncio.create_task(self._awarm_embedder())
            self._embed_warm_task = task
        try:
            await task
        except Exception:
            logger.warning("hybrid-age embed warmup failed", exc_info=True)
        db_t = time.perf_counter()
        await self._awarm_db()
        db_s = time.perf_counter() - db_t
        self.warmup_timing = {
            "embed_s": float(getattr(self, "_warmup_embed_s", 0.0)),
            "db_s": db_s,
            "blocked_s": time.perf_counter() - t0,
        }
        logger.info(
            "hybrid-age warmup embed_s=%.3f db_s=%.3f blocked_s=%.3f",
            self.warmup_timing["embed_s"],
            self.warmup_timing["db_s"],
            self.warmup_timing["blocked_s"],
        )

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """Sync recall. Never raises — returns "" on any failure."""
        if not (query or "").strip():
            return ""
        try:
            result = self._run(self._aprefetch(query), timeout=self.config.prefetch_timeout_s + 1.0)
            return result or ""
        except TimeoutError:
            self._mark_prefetch_timeout(query)
            return ""
        except Exception:
            # Read-path failure. Same return as empty recall (""). Log is the distinguish.
            self.last_prefetch_outcome = "error"
            logger.exception("prefetch failed")
            return ""

    async def _aembed_and_search(self, query: str, k: int) -> tuple[Optional[list], List[dict]]:
        """Shared embed+vector_search call. Spec 8 (T8.3, test 6/7): both
        prefetch() and memory_search() call this SAME helper, so the two
        paths can never independently drift -- one query, one place.
        Returns (embedding, seeds) -- callers needing just the seeds can
        ignore the first element."""
        from .tokens import QUERY_TOKEN_CAP, truncate_tokens

        enriched = self._enrich_query(query)
        emb = await self.embedder.embed_text(
            truncate_tokens(enriched, QUERY_TOKEN_CAP), as_query=True
        ) if self.embedder else None
        if not (emb and self.store):
            return emb, []
        seeds = await self.store.vector_search(
            vec_to_literal(emb), k, agent_identity=self._agent_identity,
        )
        return emb, seeds

    async def _aprefetch(self, query: str) -> str:
        t0 = time.perf_counter()
        deadline = asyncio.get_running_loop().time() + self.config.prefetch_timeout_s
        try:
            async with asyncio.timeout_at(deadline):
                t_embed = time.perf_counter()
                emb, seeds = await self._aembed_and_search(query, self.config.vector_k)
                t_vec = time.perf_counter()
                logger.info(
                    "prefetch k=%s hnsw.ef_search=%s seeds=%s",
                    self.config.vector_k,
                    clamp_hnsw_ef_search(getattr(self.store, "hnsw_ef_search", 100)),
                    len(seeds),
                )
                kept_seeds = []
                for s in seeds:
                    if s["similarity"] < self.config.min_similarity:
                        continue
                    if SECRET_RE.search(s["content"] or ""):
                        continue
                    kept_seeds.append(s)
                # The rendered block (format_span_injection) does not read graph
                # paths, so walking here cost ~600 ms per prompt for nothing.
                # The graph layer plan (Task 7) replaces this with a facts block.
                paths: List[dict] = []
                t_graph = time.perf_counter()
        except TimeoutError:
            self._mark_prefetch_timeout(query)
            return ""

        from .provider_helpers import format_span_injection, span_ref

        seed_turn_ids: set[int] = set()
        for s in kept_seeds:
            if s.get("src") != "conversation":
                continue
            raw = str(s.get("id") or "").removeprefix("conv_")
            if raw.isdigit():
                seed_turn_ids.add(int(raw))

        extra_ids: list[int] = []
        extra_seen: set[int] = set()
        for p in paths:
            for tid in p.get("provenance_turns") or []:
                try:
                    n = int(tid)
                except (TypeError, ValueError):
                    continue
                if n in seed_turn_ids or n in extra_seen:
                    continue
                extra_seen.add(n)
                extra_ids.append(n)
        bodies: dict[int, dict] = {}
        fetcher = getattr(self.store, "conversations_by_ids", None)
        if extra_ids and callable(fetcher):
            try:
                async with asyncio.timeout_at(deadline):
                    fetched_rows = await fetcher(extra_ids)
            except TimeoutError:
                self._mark_prefetch_timeout(query)
                return ""
            for row in fetched_rows:
                try:
                    bodies[int(row["id"])] = row
                except (TypeError, ValueError, KeyError):
                    continue
        for p in paths:
            if p.get("content"):
                continue
            for tid in p.get("provenance_turns") or []:
                try:
                    row = bodies.get(int(tid))
                except (TypeError, ValueError):
                    continue
                if not row or not (row.get("content") or "").strip():
                    continue
                p["content"] = str(row.get("content") or "").strip()
                p["turn_id"] = int(tid)
                p["session_id"] = row.get("session_id")
                p["created_at"] = row.get("ts")
                break

        seed_payload = []
        for s in kept_seeds:
            chunk_id = (
                str(s.get("id") or "")
                if str(s.get("id") or "").startswith("conv_")
                else f"conv_{s.get('id')}"
            )
            attached = (
                [p for p in paths if p.get("chunk_id") == chunk_id]
                if s.get("src") == "conversation"
                else []
            )
            best_w = best_c = best_decay = best_score = None
            if attached:
                p0 = attached[0]
                best_w = p0.get("weight")
                best_c = p0.get("cosine")
                best_decay = p0.get("decay")
                best_score = p0.get("score")
            turn_id = None
            raw_id = str(s.get("id") or "").removeprefix("conv_")
            if s.get("src") == "conversation" and raw_id.isdigit():
                turn_id = int(raw_id)
            seed_payload.append({
                "score": s["similarity"],
                "src": s.get("src"),
                "id": s.get("id"),
                # PR #117 review: source-qualified id for rendering, so a
                # memory_entry/doc_chunk pointer is fetchable by memory_get.
                "ref": span_ref(s.get("src"), s.get("id")),
                "content": (s.get("content") or "").strip(),
                "paths": attached[:3],
                "session_id": s.get("session_id"),
                "created_at": s.get("ts") or s.get("created_at"),
                "turn_id": turn_id,
                "best_weight": best_w,
                "best_cosine": best_c,
                "best_decay": best_decay,
                "best_score": best_score,
            })
        seed_payload.sort(key=lambda x: x["score"], reverse=True)
        selected = self._budget_seeds(seed_payload)
        self._last_recall_count = len(selected)
        # Provenance-first packing: speaker + ±1 neighbor per hit, two bins.
        # Neighbors are packed context (never embedded); uptake stays unknown
        # until the classifier runs. Revert to format_injection(selected) below
        # to restore seed+path rendering.
        from collections.abc import Awaitable

        neighbor_fetcher: Callable[[list], Awaitable[dict]] | None = getattr(
            self.store, "conversations_neighbors", None
        )
        neighbor_map: dict = {}
        if selected and callable(neighbor_fetcher):
            try:
                async with asyncio.timeout_at(deadline):
                    hit_turn_ids = [s["turn_id"] for s in selected if s.get("turn_id")]
                    neighbor_map = await neighbor_fetcher(hit_turn_ids)
            except TimeoutError:
                self._mark_prefetch_timeout(query)
                return ""
            except Exception:
                logger.exception("neighbor fetch failed")
                neighbor_map = {}
        for s in selected:
            if s.get("src") in ("doc_chunk", "memory_entry"):
                s["role"] = "doc"
                continue
            nb = neighbor_map.get(s.get("turn_id")) or {}
            if nb.get("self_role"):
                s["role"] = nb["self_role"]
            for key in ("prev", "next"):
                row = nb.get(key) or {}
                body = str(row.get("content") or "")
                if not body.strip() or SECRET_RE.search(body):
                    continue
                s[key] = {
                    "turn_id": row.get("turn_id"),
                    "role": row.get("role"),
                    "content": body,
                    "ts": row.get("ts"),
                }
        # Uptake + claim overlays for contract binning. Same graceful
        # degradation as neighbors: pre-migration stores simply lack the
        # method and every hit packs as uptake-unknown.
        if selected:
            try:
                async with asyncio.timeout_at(deadline):
                    await self._aspan_overlays(selected)
            except TimeoutError:
                self._mark_prefetch_timeout(query)
                return ""
        from .tokens import count_tokens, injection_token_cap

        # Sprint 4 (item 5): one SQL aggregate line for count/sum/date_diff/latest
        # questions, carved from the cap (never added to it). Flag off: "" and
        # the cap below is exactly today's.
        agg_line = await self._aquantity_line(query, deadline)
        cap = injection_token_cap(self.config.max_tokens)
        if agg_line:
            cap = max(1, cap - count_tokens(agg_line) - 4)

        if getattr(self.config, "retrieval_mode", "vector") == "hybrid":
            try:
                from .provider_helpers import format_facts
                from .retrieve_hybrid import retrieve_hybrid

                async with asyncio.timeout_at(deadline):
                    hybrid_result = await retrieve_hybrid(
                        self.store,
                        self._agent_identity,
                        query,
                        vec_to_literal(emb),
                        kept_seeds,
                    )
                block = format_facts(
                    hybrid_result["facts"],
                    total_token_budget=cap,
                )
            except TimeoutError:
                self._mark_prefetch_timeout(query, hybrid=True)
                return ""
            except Exception:
                self.last_prefetch_outcome = "error"
                logger.exception("hybrid prefetch failed")
                return ""
        else:
            if bool(getattr(self.config, "tiered_injection", False)):
                # Spec 8: tiered injection, explicit opt-in via config.
                block = format_span_injection(
                    selected, token_budget=cap,
                    full_span_cap=int(getattr(self.config, "full_span_cap", 4)),
                    pointer_cap=int(getattr(self.config, "pointer_cap", 15)),
                    pointer_token_budget=int(getattr(self.config, "pointer_token_budget", 300)),
                )
            else:
                # Off (default): explicit "no cap" values reproduce the
                # exact pre-Spec-8 behavior -- format_span_injection's own
                # defaults are now tiered, so the gate must be enforced
                # HERE, not left to the function's defaults.
                block = format_span_injection(
                    selected, token_budget=cap,
                    full_span_cap=10**9, pointer_cap=0, pointer_token_budget=0,
                )
        if agg_line:
            from .quantities import attach_aggregate

            block = attach_aggregate(block, agg_line)
        if not (block or "").strip():
            logger.info("prefetch empty recall")
            self.last_prefetch_outcome = "empty"
        else:
            self.last_prefetch_outcome = "ok"
        graph_n = sum(len(s.get("paths") or []) for s in selected)
        logger.info(
            "prefetch seeds=%d graph=%d kept=%d chars=%d "
            "embed_ms=%.0f vector_ms=%.0f graph_ms=%.0f total_ms=%.0f",
            len(seeds), graph_n, len(selected), len(block),
            (t_embed - t0) * 1000, (t_vec - t_embed) * 1000,
            (t_graph - t_vec) * 1000, (time.perf_counter() - t0) * 1000,
        )
        shadow_rate = float(getattr(self.config, "shadow_sample_rate", 0.2))
        if self._shadow_hook is not None and (
            not getattr(self, "_shadow_enabled", False) or random.random() < shadow_rate
        ):
            try:
                from .shadow import schedule_shadow

                shadow_args = (
                    query,
                    [s.get("id") for s in selected],
                    {
                        "embed": round((t_embed - t0) * 1000, 1),
                        "vector": round((t_vec - t_embed) * 1000, 1),
                        "total": round((time.perf_counter() - t0) * 1000, 1),
                    },
                )
                if getattr(self, "_shadow_enabled", False):
                    schedule_shadow(
                        self._shadow_hook,
                        *shadow_args,
                        vec_to_literal(emb),
                        kept_seeds,
                        self._agent_identity,
                    )
                else:
                    schedule_shadow(self._shadow_hook, *shadow_args)
            except Exception:
                logger.warning("shadow hook not scheduled", exc_info=True)
        return block

    async def _aquantity_line(self, query: str, deadline: float) -> str:
        """The prefetch aggregate line, or "" (flag off, lookup route, no store method, miss-by-error).

        Owner-scoped SQL only, no model. A failure or timeout drops the line and
        keeps today's excerpts; it never fails the prefetch. Nothing from the
        query or the rows is logged.
        """
        if not bool(getattr(self.config, "quantity_aggregate", False)):
            return ""
        from .quantities import classify_aggregate, format_aggregate_line

        aq = classify_aggregate(query)
        if aq.route == "lookup":
            return ""
        enabled = tuple(getattr(self.config, "quantity_aggregate_routes", ("date_diff",)) or ())
        if aq.route not in enabled and not (aq.route == "sum" and f"sum_{aq.unit_class}" in enabled):
            return ""  # a disabled route keeps today's bytes (count / sum / latest by default)
        fetch = getattr(self.store, "aggregate_quantities", None)
        if not callable(fetch):
            return ""
        by_turns = getattr(self.store, "date_diff_from_turns", None)
        embedder = getattr(self, "embedder", None)
        try:
            async with asyncio.timeout_at(deadline):
                result = None
                if aq.route == "date_diff" and len(aq.item_phrases) == 2 and callable(by_turns) and embedder:
                    # The two named events' own turns, found by embedding each event phrase.
                    vecs = await embedder.embed_texts(list(aq.item_phrases), as_query=True)
                    if vecs and len(vecs) == 2 and all(vecs):
                        result = await by_turns(self._agent_identity, aq, [vec_to_literal(v) for v in vecs])
                if result is None:
                    result = await fetch(self._agent_identity, aq)
        except TimeoutError:
            logger.warning("quantity aggregate timed out; excerpts only")
            return ""
        except Exception:
            logger.warning("quantity aggregate failed; excerpts only", exc_info=True)
            return ""
        if aq.route != "date_diff" and (result.value is None or result.rows == 0):
            return ""  # Sprint 4b: a count / sum / latest miss injects nothing (flag-off bytes)
        return format_aggregate_line(result)

    def _enrich_query(self, query: str) -> str:
        parts = [query]
        if self._recent_topics:
            parts.append("Topics: " + ", ".join(self._recent_topics[-5:]))
        if self._recent_turns:
            parts.append("Recent: " + self._recent_turns[-1][:150])
        return " | ".join(parts)

    async def _expand_paths(
        self,
        seeds: List[dict],
        *,
        q_vec: list[float] | None,
    ) -> List[dict]:
        from .provider_helpers import format_triple, parse_agtype_vertex
        from .walk import WalkHypothesis, parse_embedding

        if not seeds or self.store is None or not q_vec:
            return []

        conversation_seeds = [s for s in seeds if s.get("src") == "conversation"]
        conv_ids = [
            int(str(s["id"]).removeprefix("conv_"))
            for s in conversation_seeds
            if str(s.get("id") or "").removeprefix("conv_").isdigit()
        ]
        passports = await self.store.passports_for_conversations(conv_ids)
        seeds_by_chunk = {
            (
                str(s["id"])
                if str(s["id"]).startswith("conv_")
                else f"conv_{s['id']}"
            ): s
            for s in conversation_seeds
        }

        hypotheses: list[WalkHypothesis] = []
        for passport in passports:
            seed = seeds_by_chunk.get(str(passport.get("chunk_id") or ""))
            if seed is None:
                continue
            chunk_vec = parse_embedding(seed.get("embedding"))
            if not chunk_vec:
                continue
            hypotheses.append(
                WalkHypothesis(
                    noun_id=int(passport["noun_id"]),
                    chunk_id=str(passport["chunk_id"]),
                    session_id=str(passport.get("session_id") or ""),
                    turn_id=int(passport["turn_id"]),
                    sim=float(seed["similarity"]),
                    chunk_vec=chunk_vec,
                )
            )
        if not hypotheses:
            return []
        rows = await self.store.expand_graph(
            hypotheses,
            q_vec=q_vec,
            hops=2,
            k=int(getattr(self.config, "vector_k", 8)),
        )
        paths: List[dict] = []
        seen: set[str] = set()
        for row in rows:
            audit = getattr(row, "audit", {}) or {}
            n, rel, m = row[0], row[1], row[2]
            w = float(row[3]) if len(row) > 3 else 0.5
            c = float(row[4]) if len(row) > 4 else 0.5
            decay = float(row[5]) if len(row) > 5 else 0.5
            if len(row) <= 6:
                continue
            score = float(row[6])
            triple = format_triple(n, rel, m)
            if not triple or "->" not in triple:
                continue
            triple = f"{triple} w={w:.2f} c={c:.2f}"
            dedup_key = (
                f"{audit.get('chunk_id')}:{audit.get('turn_id')}:"
                f"{audit.get('hop')}:{triple}"
            )
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            src = parse_agtype_vertex(n) or {}
            dst = parse_agtype_vertex(m) or {}
            paths.append({
                "from_vid": str(src.get("id") or ""),
                "from_name": str(src.get("name") or ""),
                "to_name": str(dst.get("name") or ""),
                "triple": triple,
                "rel": "" if rel is None else str(rel).strip('"'),
                "weight": w,
                "cosine": c,
                "decay": decay,
                "score": score,
                "session_id": audit.get("session_id"),
                "turn_id": audit.get("turn_id"),
                "chunk_id": audit.get("chunk_id"),
                "hop": audit.get("hop"),
                "provenance_turns": list(audit.get("provenance_turns") or []),
            })
        paths = await self._owner_scoped_paths(paths)
        return paths[:16]

    async def _owner_scoped_paths(self, paths: List[dict]) -> List[dict]:
        """Drop graph paths with no provenance from this memory owner.

        noun / semantic_edge are shared across owners. A path survives only if at
        least one of its provenance turns was written by this owner, and its
        provenance is trimmed to those turns, so another profile's turns and the
        labels they introduced never reach this prompt.
        """
        owner = getattr(self, "_agent_identity", None)
        lookup = getattr(self.store, "owned_turn_ids", None)
        if not owner or not callable(lookup) or not paths:
            return paths
        candidate: set[int] = set()
        for p in paths:
            for tid in p.get("provenance_turns") or []:
                try:
                    candidate.add(int(tid))
                except (TypeError, ValueError):
                    continue
        owned = await lookup(sorted(candidate), owner) if candidate else set()
        kept: List[dict] = []
        for p in paths:
            mine = []
            for tid in p.get("provenance_turns") or []:
                try:
                    if int(tid) in owned:
                        mine.append(int(tid))
                except (TypeError, ValueError):
                    continue
            if not mine:
                continue
            kept.append({**p, "provenance_turns": mine})
        return kept

    def _budget_seeds(self, seeds: List[dict]) -> List[dict]:
        from .tokens import count_tokens, injection_token_cap

        out: List[dict] = []
        used = 40
        cap = injection_token_cap(self.config.max_tokens)
        for s in seeds:
            excerpt = (s.get("content") or "")[:400]
            est = count_tokens(excerpt) + 8
            if used + est > cap:
                continue
            out.append(s)
            used += est
        return out

    # -- misc ABC surface ----------------------------------------------------------

    def system_prompt_block(self) -> str:
        return "Hybrid AGE memory is active. Relevant facts are auto-injected each turn."

    def on_session_end(self, messages: Any) -> None:
        self._session_end_callbacks = getattr(self, "_session_end_callbacks", 0) + 1
        logger.info(
            "model extraction session-end callback observed count=%d",
            self._session_end_callbacks,
        )
        store = self.store
        loop = self._loop
        owner = self._agent_identity
        session_id = self._session_id
        if store is None or loop is None or not loop.is_running() or not owner or not session_id:
            return
        flush = getattr(store, "job_flush_model_batches", None)
        if not callable(flush):
            logger.error("model extraction session flush is unavailable")
            return
        try:
            if self._write_queue is not None:
                asyncio.run_coroutine_threadsafe(
                    self._write_queue.join(), loop
                ).result(timeout=SHUTDOWN_DRAIN_S)
            flushed = asyncio.run_coroutine_threadsafe(
                flush(owner, session_id), loop
            ).result(timeout=2.0)
            logger.info(
                "model extraction session-end flush completed batches=%s callbacks=%d",
                flushed,
                self._session_end_callbacks,
            )
        except Exception:
            logger.warning(
                "model extraction session flush failed; idle flush remains available",
                exc_info=True,
            )

        if bool(getattr(self.config, "work_capture", False)):
            try:
                asyncio.run_coroutine_threadsafe(
                    self._aenqueue_extract_work(store, owner, session_id), loop
                ).result(timeout=2.0)
            except Exception:
                logger.warning("extract_work enqueue failed", exc_info=True)

    async def _aenqueue_extract_work(self, store: Any, owner: str, session_id: str) -> None:
        """Spec 5 T5.2 + Spec 7 T7.2: enqueue one extract_work job per
        detected task segment in this session (find_segment_boundaries),
        not one job for the whole session. Idempotent per segment via
        _extract_work_op_id, same as before -- a segment's op_id is scoped
        to its own span range, so the 1-job-to-1-item shape and the
        UNIQUE (owner, source_op_id) constraint need no change (7.4).

        Spec 7 T7.5: a session already covered by a pre-Spec-7 whole-
        session work_item (topic_key `session:{session_id}`, no segment
        suffix) is left alone here -- re-splitting it is a deliberate,
        opt-in backfill operation, never silent. Only _aenqueue_extract_work
        is called this way; this is the single call site in this codebase,
        always invoked from on_session_end, so every segment returned
        (open or closed) is ready to enqueue -- there is no mid-session
        call that would need to leave the tail for later."""
        job_add = getattr(store, "job_add", None)
        if not callable(job_add):
            return
        from .turn_boundaries import find_segment_boundaries
        try:
            pool = getattr(store, "pool", None)
            if pool is None:
                return
            async with pool.acquire() as conn:
                legacy_item = await conn.fetchval(
                    "SELECT 1 FROM work_item WHERE owner = $1 AND session_id = $2 "
                    "AND topic_key = $3 LIMIT 1",
                    owner, session_id, f"session:{session_id}",
                )
                if legacy_item:
                    return  # pre-Spec-7 whole-session item exists; T7.5 handles re-splitting, not this path
                spans = await conn.fetch(
                    "SELECT id, role, content FROM conversations "
                    "WHERE agent_identity = $1 AND session_id = $2 ORDER BY id",
                    owner, session_id,
                )
            if not spans:
                return  # nothing durable yet for this session -- nothing to capture
            segments = find_segment_boundaries(
                [{"id": s["id"], "role": s["role"], "content": s["content"]} for s in spans]
            )
            for seg in segments:
                op_id = _extract_work_op_id(session_id, seg.first_span_id, seg.last_span_id)
                payload = _extract_work_payload(owner, session_id, seg.first_span_id, seg.last_span_id)
                await job_add(owner, "extract_work", op_id, payload, session_id=session_id)
        except Exception:
            logger.warning("extract_work enqueue failed", exc_info=True)

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        if not bool(getattr(self.config, "tiered_injection", False)):
            return []  # pure context mode — no tools (default, Gate G8)
        max_ids = int(getattr(self.config, "memory_get_max_ids", 10))
        max_k = int(getattr(self.config, "memory_search_max_k", 10))
        return [
            {
                "name": "memory_get",
                "description": (
                    "Fetch full content for memory ids shown as <pointer> "
                    "or <span> elements in your context. Pass each id exactly "
                    "as shown (e.g. \"123\", \"mem:45\", \"doc:ab12\"). Ids that "
                    "don't exist, or that aren't yours, come back as 'not "
                    "found' -- never another row. A body cut by the output "
                    "budget is listed under 'truncated' with a next_offset; "
                    "call again with that id and offset to continue."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": max_ids,
                            "description": f"Up to {max_ids} memory ids per call, as shown in context.",
                        },
                        "offset": {
                            "type": "integer", "minimum": 0,
                            "description": (
                                "Character offset to resume a truncated memory "
                                "(use next_offset from a previous call)."
                            ),
                        },
                    },
                    "required": ["ids"],
                },
            },
            {
                "name": "memory_search",
                "description": "Search your own memory beyond what's already shown in context.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "k": {
                            "type": "integer", "maximum": max_k,
                            "description": f"Number of results, up to {max_k}.",
                        },
                    },
                    "required": ["query"],
                },
            },
        ]

    def on_turn_start(self, turn_number: int, message: str, **kwargs: Any) -> None:
        """Spec 8: reset the per-turn memory_get/memory_search call budget
        at the start of every turn -- a model cannot bank unused calls
        across turns, and a new turn always starts with a fresh budget."""
        self._memory_tool_calls_this_turn = 0

    def handle_tool_call(self, tool_name: str, args: Dict[str, Any], **kwargs: Any) -> Any:
        if not bool(getattr(self.config, "tiered_injection", False)):
            return json.dumps({"error": "pure context mode — no tools"})
        if tool_name not in ("memory_get", "memory_search"):
            return json.dumps({"error": f"unknown tool {tool_name!r}"})
        cap = int(getattr(self.config, "memory_tool_calls_per_turn", 5))
        used = getattr(self, "_memory_tool_calls_this_turn", 0)
        if used >= cap:
            return json.dumps(
                {"error": f"memory tool call budget ({cap} per turn) exceeded"}
            )
        self._memory_tool_calls_this_turn = used + 1
        timeout = float(getattr(self.config, "prefetch_timeout_s", 2.0)) + 1.0
        try:
            if tool_name == "memory_get":
                raw_ids = args.get("ids") or []
                max_ids = int(getattr(self.config, "memory_get_max_ids", 10))
                if len(raw_ids) > max_ids:
                    return json.dumps(
                        {"error": f"memory_get accepts at most {max_ids} ids per call"}
                    )
                try:
                    offset = max(0, int(args.get("offset") or 0))
                except (TypeError, ValueError):
                    return json.dumps({"error": "memory_get offset must be a non-negative integer"})
                return self._run(self._amemory_get(raw_ids, offset), timeout=timeout)
            query = str(args.get("query") or "")
            k = int(args.get("k") or 5)
            max_k = int(getattr(self.config, "memory_search_max_k", 10))
            if k > max_k:
                return json.dumps({"error": f"memory_search k must be <= {max_k}"})
            return self._run(self._amemory_search(query, k), timeout=timeout)
        except Exception:
            logger.exception("memory tool call failed: %s", tool_name)
            return json.dumps({"error": "memory tool call failed"})

    async def _aspan_overlays(self, items: list) -> None:
        """Uptake + claim overlays for contract binning, applied in place to
        conversation items (``turn_id`` set). Shared by prefetch,
        memory_search and memory_get so the same stored evidence renders
        with the same provenance on every path. Pre-migration stores
        (42P01) degrade quietly to uptake-unknown; TimeoutError propagates
        so a caller's deadline still wins."""
        from collections.abc import Awaitable

        overlay_fetcher: Callable[[list], Awaitable[dict]] | None = getattr(
            self.store, "span_overlays", None
        )
        ids = [s["turn_id"] for s in items if s.get("turn_id") is not None]
        if not ids or not callable(overlay_fetcher):
            return
        try:
            overlays = await overlay_fetcher(ids)
        except TimeoutError:
            raise
        except Exception as exc:
            # 42P01 undefined_table = pre-migration store: quiet skip.
            # Anything else is a real failure and stays loud.
            if getattr(exc, "sqlstate", "") == "42P01":
                logger.debug("span overlay tables absent (pre-migration)")
            else:
                logger.exception("overlay fetch failed")
            overlays = {}
        for s in items:
            if s.get("turn_id") is None:
                continue
            ov = overlays.get(s.get("turn_id")) or {}
            if ov.get("uptake"):
                s["uptake"] = ov["uptake"]
            s["live_claims"] = ov.get("live_claims", 0)
            if ov.get("retracted"):
                s["retracted"] = ov["retracted"]

    async def _amemory_get(self, ids: list, offset: int = 0) -> str:
        """Spec 8, T8.3: server-side id validation, owner-scoped fetch.

        PR #117 review: ids are source-qualified (bare number =
        conversation, ``mem:<n>`` = memory_entry, ``doc:<id>`` = doc_chunk,
        exactly as rendered by prefetch/search) and each is fetched from
        its own table with the SAME scope vector_search used to surface it
        -- a made-up or foreign-owner id comes back "not found", never
        another row and never a same-numbered row from another source.
        Bodies render through format_fetched_spans (full content, explicit
        truncation + offset pagination), not through another disclosure
        tier. Owner/profile scope is this instance's self._agent_identity,
        bound at initialize()."""
        from .provider_helpers import format_fetched_spans, parse_span_ref, span_ref
        from .tokens import injection_token_cap

        results: Dict[str, str] = {}
        wanted: list[tuple[str, str, Any]] = []  # (key shown to caller, src, id)
        for raw in ids:
            parsed = parse_span_ref(raw)
            if parsed is None:
                results[str(raw)] = "invalid id"
                continue
            src, key = parsed
            wanted.append((str(raw).strip() if isinstance(raw, str) else str(raw), src, key))

        def _ids(src: str) -> list:
            return list(dict.fromkeys(k for _, s, k in wanted if s == src))

        found: Dict[tuple[str, str], dict] = {}
        if self.store is not None:
            conv_ids = _ids("conversation")
            if conv_ids:
                for r in await self.store.conversations_by_ids(
                    conv_ids, agent_identity=self._agent_identity
                ):
                    found[("conversation", str(int(r["id"])))] = {
                        "turn_id": int(r["id"]),
                        "speaker": r.get("role") or "unknown",
                        "created_at": str(r.get("ts") or ""),
                        "content": r.get("content") or "",
                    }
            mem_ids = _ids("memory_entry")
            mem_fetch = getattr(self.store, "memory_entries_by_ids", None)
            if mem_ids and callable(mem_fetch):
                for r in await mem_fetch(mem_ids, agent_identity=self._agent_identity):
                    found[("memory_entry", str(int(r["id"])))] = {
                        "speaker": "doc",
                        "created_at": str(r.get("created_at") or ""),
                        "content": r.get("content") or "",
                    }
            doc_ids = _ids("doc_chunk")
            doc_fetch = getattr(self.store, "doc_chunks_by_ids", None)
            if doc_ids and callable(doc_fetch):
                for r in await doc_fetch(doc_ids):
                    found[("doc_chunk", str(r["id"]))] = {
                        "speaker": "doc",
                        "created_at": str(r.get("created_at") or ""),
                        "content": r.get("content") or "",
                    }
        items = []
        seen: set[tuple[str, str]] = set()
        for shown, src, key in wanted:
            row = found.get((src, str(key)))
            if row is None:
                results[shown] = "not found"
                continue
            if (src, str(key)) in seen:
                continue
            seen.add((src, str(key)))
            item = dict(row)
            item["ref"] = span_ref(src, key)
            item.setdefault("uptake", "unknown")
            items.append(item)
        await self._aspan_overlays(items)
        block, truncated, omitted = (
            format_fetched_spans(
                items,
                token_budget=injection_token_cap(self.config.max_tokens),
                offset=offset,
            )
            if items else ("", {}, [])
        )
        payload: Dict[str, Any] = {"result": block or "no matches"}
        if truncated:
            payload["truncated"] = truncated
        if omitted:
            payload["omitted"] = omitted
            payload["omitted_note"] = "output budget reached -- fetch these ids in another call"
        if results:
            payload["not_found_or_invalid"] = results
        return json.dumps(payload)

    async def _amemory_search(self, query: str, k: int) -> str:
        """Spec 8, T8.3: the SAME embed+vector_search call prefetch uses
        (_aembed_and_search) -- no second, independently-written query.

        PR #117 review: hits carry the same provenance prefetch gives them
        -- real conversation role (owner-scoped lookup), uptake/claim
        overlays (so a repaired assistant attempt still renders as a
        superseded note), ``doc`` speaker for memory_entry/doc_chunk -- and
        source-qualified ids that memory_get can follow."""
        from .provider_helpers import format_span_injection, span_ref
        from .tokens import injection_token_cap

        _emb, seeds = await self._aembed_and_search(query, k)
        items: list[dict] = []
        for s in seeds:
            if s["similarity"] < self.config.min_similarity:
                continue
            if SECRET_RE.search(s.get("content") or ""):
                continue
            src = s.get("src")
            turn_id = None
            raw_id = str(s.get("id") or "").removeprefix("conv_")
            if src == "conversation" and raw_id.isdigit():
                turn_id = int(raw_id)
            items.append({
                "ref": span_ref(src, s.get("id")),
                "turn_id": turn_id,
                "src": src,
                "content": s.get("content") or "",
                "speaker": "doc" if src in ("doc_chunk", "memory_entry") else "unknown",
                "uptake": "unknown",
                "created_at": str(s.get("ts") or ""),
                "score": s.get("similarity"),
            })
        conv_ids = [i["turn_id"] for i in items if i["turn_id"] is not None]
        role_fetch = getattr(self.store, "conversations_by_ids", None)
        if conv_ids and callable(role_fetch):
            try:
                rows = await role_fetch(conv_ids, agent_identity=self._agent_identity)
                roles = {int(r["id"]): r.get("role") for r in rows}
            except Exception:
                logger.exception("memory_search role lookup failed")
                roles = {}
            for i in items:
                if i["turn_id"] is not None and roles.get(i["turn_id"]):
                    i["speaker"] = roles[i["turn_id"]]
        await self._aspan_overlays(items)
        block = format_span_injection(
            items,
            token_budget=injection_token_cap(self.config.max_tokens),
            full_span_cap=int(getattr(self.config, "full_span_cap", 4)),
            pointer_cap=int(getattr(self.config, "pointer_cap", 15)),
            pointer_token_budget=int(getattr(self.config, "pointer_token_budget", 300)),
        ) if items else ""
        return json.dumps({"result": block or "no matches"})

    # -- config schema (powers `hermes memory setup`) -------------------------------

    def get_config_schema(self) -> List[Dict[str, Any]]:
        return [dict(f) for f in CONFIG_SCHEMA_FIELDS]

    def save_config(self, values: Dict[str, Any], hermes_home: str) -> None:
        """Write non-secret behavior knobs to hybrid_age: in config.yaml.
        
        Atomic write (temp file + os.rename) preserving unrelated keys on partial update.
        """
        import os
        import tempfile

        path = os.path.join(hermes_home, "config.yaml")
        secret_keys = {f["key"] for f in CONFIG_SCHEMA_FIELDS if f.get("secret")}
        knobs = {k: v for k, v in (values or {}).items() if k not in secret_keys and v is not None}
        doc: Dict[str, Any] = {}
        yaml_mod = None
        try:
            import yaml

            yaml_mod = yaml
            with open(path, "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh) or {}
        except FileNotFoundError:
            pass
        except Exception:
            doc = {}
        existing = dict(doc.get("hybrid_age") or {}) if isinstance(doc.get("hybrid_age"), dict) else {}
        existing.update(knobs)
        doc["hybrid_age"] = existing
        os.makedirs(hermes_home, exist_ok=True)
        # Atomic write: temp file + rename to avoid partial/corrupt writes
        fd, temp_path = tempfile.mkstemp(dir=hermes_home, prefix=".config.yaml.", suffix=".tmp", text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                if yaml_mod is not None:
                    yaml_mod.safe_dump(doc, fh, sort_keys=False)
                else:
                    json.dump(doc, fh, indent=2)
            os.replace(temp_path, path)
        except Exception:
            try:
                os.unlink(temp_path)
            except Exception:
                pass
            raise

    # -- shutdown ---------------------------------------------------------------

    def shutdown(self) -> None:
        """Drain queue <=5s, close pool, stop loop."""
        deadline = time.monotonic() + SHUTDOWN_DRAIN_S
        if self._loop is not None and self._write_queue is not None:
            try:
                loop = self._loop
                q = self._write_queue
                remaining = max(0.05, deadline - time.monotonic())
                done = threading.Event()

                async def _drain_then_stop() -> None:
                    try:
                        await asyncio.wait_for(
                            q.join(), timeout=max(0.1, deadline - time.monotonic())
                        )
                    except (asyncio.TimeoutError, TimeoutError):
                        pass
                    finally:
                        q.put_nowait(None)  # stop sentinel
                        done.set()

                asyncio.run_coroutine_threadsafe(_drain_then_stop(), loop)
                done.wait(timeout=remaining)
            except Exception:
                logger.debug("drain on shutdown failed", exc_info=True)

        # Only close the pool if the drain completed cleanly; if writes are
        # still in flight, closing here would yank connections out from under
        # them. The loop teardown below handles cleanup in that case.
        drained = self._write_queue is None or self._write_queue.empty()
        if not drained and self.store is not None and self._loop is not None:
            try:
                released = asyncio.run_coroutine_threadsafe(
                    self.store.outbox_release(self._outbox_owner), self._loop
                ).result(timeout=1.0)
                logger.info("hybrid-age shutdown: released %s outbox claim(s) for replay", released)
            except Exception:
                logger.debug("outbox release on shutdown failed", exc_info=True)
        if not drained:
            logger.warning(
                "hybrid-age shutdown: write queue still busy after %ss drain — "
                "abandoning %d queued write(s); pool left for loop teardown",
                SHUTDOWN_DRAIN_S, self._write_queue.qsize() if self._write_queue else 0,
            )
        elif (
            self.pool is not None
            and self._loop is not None
            and self._loop.is_running()
        ):
            try:
                asyncio.run_coroutine_threadsafe(
                    self._pool_close(), self._loop
                ).result(timeout=max(0.2, deadline - time.monotonic()))
            except Exception:
                logger.debug("pool close on shutdown failed", exc_info=True)
        self.pool = None

        # Cancel and wait on the loop so tasks finish before it stops (otherwise asyncio
        # reports "Task was destroyed but it is pending"). The drain is cancelled only
        # when it did not finish: its queued and in-flight writes are in the outbox
        # with released claims, and replay is idempotent by op_id.
        tasks = [getattr(self, "_outbox_task", None), getattr(self, "_extraction_task", None)]
        if not drained:
            tasks.append(getattr(self, "_drain_task", None))
        pending = [t for t in tasks if t is not None and not t.done()]
        if pending and self._loop is not None and self._loop.is_running():
            async def _cancel_tasks() -> None:
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

            try:
                asyncio.run_coroutine_threadsafe(_cancel_tasks(), self._loop).result(timeout=1.0)
            except Exception:
                logger.debug("task cancel on shutdown failed", exc_info=True)
        if self._loop is not None:
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                logger.debug("loop stop failed on shutdown", exc_info=True)

    async def _pool_close(self) -> None:
        if self.pool is not None:
            await self.pool.close()

    # -- internals -----------------------------------------------------------------

    def _run(self, coro, timeout: float = 3.0):
        if self._loop is None:
            return asyncio.run(coro)
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    def _track_turn(self, user_content: str, assistant_content: str) -> None:
        self._recent_turns.append(f"User: {(user_content or '')[:200]}")
        self._recent_turns.append(f"Assistant: {(assistant_content or '')[:200]}")
        if len(self._recent_turns) > self._max_turns:
            self._recent_turns = self._recent_turns[-self._max_turns:]
        self._extract_topics(user_content or "", assistant_content or "")

    def _extract_topics(self, *texts: str) -> None:
        for text in texts:
            for match in re.finditer(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}\b", text):
                topic = match.group()
                if topic and topic not in self._recent_topics:
                    self._recent_topics.append(topic)
        if len(self._recent_topics) > self._max_topics:
            self._recent_topics = self._recent_topics[-self._max_topics:]
