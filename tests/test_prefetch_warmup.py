"""Cold-start prefetch: the first call after initialize must hit stored
context inside ``prefetch_timeout_s``, and a timeout must be logged and
counted instead of looking like an empty recall.

The sleeps below are test controls, not measurements of the ONNX loader
or Postgres. ``prefetch_timeout_s`` stays at its default of 2 seconds.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time

import pytest

from hermes_memory.config import HybridAgeConfig
from hermes_memory.provider import HybridAgeMemoryProvider

STORED = "The atlas lives in Card Nine."
# Throwaway DSN. Port 9 is discard; never 5450 or 5452, never hermes_memory.
_DSN = "postgres://hermes:throwaway@127.0.0.1:9/hermes_test_warmup"


def _config(**overrides) -> HybridAgeConfig:
    fields = dict(
        dsn=_DSN,
        prefetch_timeout_s=0.15,
        min_similarity=0.1,
        vector_k=5,
        max_tokens=2000,
        retrieval_mode="vector",
        embed_dim=3,
        tiered_injection=False,
    )
    fields.update(overrides)
    return HybridAgeConfig(**fields)


def _stop(provider: HybridAgeMemoryProvider) -> None:
    try:
        provider.shutdown()
    finally:
        thread = getattr(provider, "_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)


def _arm(provider, pool, store) -> None:
    """Stand-in for the part of ``_ainit`` these tests replace."""
    provider.pool = pool
    provider.store = store
    provider._drain_task = asyncio.create_task(provider._awrite_drain())


def _pay_prefetch_import_cost() -> None:
    """Load the modules the first prefetch imports, before a tight timer.

    ``_aprefetch`` imports the renderer and the token counter on first use.
    That cost is outside the cold-search budget this test is measuring.
    """
    from hermes_memory.provider_helpers import format_span_injection
    from hermes_memory.tokens import count_tokens, injection_token_cap

    count_tokens("warmup")
    injection_token_cap(1200)
    format_span_injection([], token_budget=10)


class _Pool:
    def __init__(self, pings: dict | None = None) -> None:
        self._pings = pings

    def acquire(self):
        return self

    async def __aenter__(self):
        if self._pings is not None:
            self._pings["n"] += 1
        return self

    async def __aexit__(self, *_exc) -> bool:
        return False

    async def fetchval(self, _sql: str):
        return 1

    async def close(self) -> None:
        return None


def test_prefetch_timeout_default_stays_two_seconds() -> None:
    assert HybridAgeConfig().prefetch_timeout_s == 2.0


def test_embed_warm_overlaps_database_init(monkeypatch) -> None:
    """The embedder load must run during database init, not after it."""
    events: list[tuple[str, float]] = []

    class Emb:
        async def embed_text(self, _text, *, as_query: bool = False):
            events.append(("embed_start", time.perf_counter()))
            await asyncio.sleep(0.2)
            events.append(("embed_end", time.perf_counter()))
            return [0.1, 0.2, 0.3]

    class Store:
        hnsw_ef_search = 100

        async def vector_search(self, _lit, _k, agent_identity=None):
            events.append(("search", time.perf_counter()))
            return []

    async def slow_ainit(self) -> None:
        events.append(("ainit_start", time.perf_counter()))
        await asyncio.sleep(0.2)
        events.append(("ainit_end", time.perf_counter()))
        _arm(self, _Pool(), Store())

    monkeypatch.setattr(
        "hermes_memory.provider.get_shared_embedder", lambda **_kwargs: Emb()
    )
    monkeypatch.setattr(HybridAgeMemoryProvider, "_ainit", slow_ainit)
    provider = HybridAgeMemoryProvider(config=_config(prefetch_timeout_s=2.0))
    try:
        provider.initialize("sess-overlap")
        assert provider._initialized is True
        embed_start = next(t for name, t in events if name == "embed_start")
        embed_end = next(t for name, t in events if name == "embed_end")
        ainit_start = next(t for name, t in events if name == "ainit_start")
        ainit_end = next(t for name, t in events if name == "ainit_end")
        assert embed_start < ainit_end
        assert ainit_start < embed_end
    finally:
        _stop(provider)


def test_first_prefetch_after_cold_init_returns_stored_context_within_timeout(
    monkeypatch,
) -> None:
    """A first vector search slower than the prefetch budget is paid during
    init. The prefetch that should hit stored context returns it in time.
    """
    searches = {"n": 0}
    pings = {"n": 0}

    class Emb:
        def __init__(self) -> None:
            self.calls = 0

        async def embed_text(self, _text, *, as_query: bool = False):
            self.calls += 1
            if self.calls == 1:
                await asyncio.sleep(0.05)
            return [0.4, 0.5, 0.6]

    class Store:
        hnsw_ef_search = 100

        async def vector_search(self, _lit, _k, agent_identity=None):
            searches["n"] += 1
            if searches["n"] == 1:
                await asyncio.sleep(0.4)
            return [{
                "id": "conv_7",
                "src": "conversation",
                "similarity": 0.93,
                "content": STORED,
                "session_id": "s",
            }]

    emb = Emb()

    async def fake_ainit(self) -> None:
        _arm(self, _Pool(pings), Store())

    monkeypatch.setattr(
        "hermes_memory.provider.get_shared_embedder", lambda **_kwargs: emb
    )
    monkeypatch.setattr(HybridAgeMemoryProvider, "_ainit", fake_ainit)
    cfg = _config()
    provider = HybridAgeMemoryProvider(config=cfg)
    try:
        provider.initialize("sess-cold")
        assert provider._initialized is True
        searches_after_init = searches["n"]
        pings_after_init = pings["n"]
        _pay_prefetch_import_cost()
        started = time.perf_counter()
        block = provider.prefetch("where is the atlas stored")
        elapsed = time.perf_counter() - started
    finally:
        _stop(provider)

    assert STORED in block
    assert elapsed < cfg.prefetch_timeout_s
    assert searches_after_init >= 1
    assert pings_after_init >= 1
    assert getattr(provider, "prefetch_timeouts", 0) == 0
    assert getattr(provider, "last_prefetch_outcome", "") == "ok"


def test_sync_prefetch_timeout_is_logged_and_counted(monkeypatch, caplog) -> None:
    class AlwaysSlow:
        async def embed_text(self, _text, *, as_query: bool = False):
            await asyncio.sleep(0.4)
            return [0.2, 0.2, 0.2]

    class Store:
        hnsw_ef_search = 100

        async def vector_search(self, _lit, _k, agent_identity=None):
            return [{
                "id": "conv_7",
                "src": "conversation",
                "similarity": 0.93,
                "content": STORED,
                "session_id": "s",
            }]

    async def fake_ainit(self) -> None:
        _arm(self, _Pool(), Store())

    monkeypatch.setattr(
        "hermes_memory.provider.get_shared_embedder",
        lambda **_kwargs: AlwaysSlow(),
    )
    monkeypatch.setattr(HybridAgeMemoryProvider, "_ainit", fake_ainit)
    provider = HybridAgeMemoryProvider(config=_config(prefetch_timeout_s=0.1))
    try:
        provider.initialize("sess-timeout")
        with caplog.at_level(logging.WARNING, logger="hybrid_age"):
            block = provider.prefetch("where is the atlas stored")
    finally:
        _stop(provider)

    assert block == ""
    assert getattr(provider, "prefetch_timeouts", 0) == 1
    assert getattr(provider, "last_prefetch_outcome", "") == "timeout"
    assert "prefetch timeout" in caplog.text
    assert "timeouts=1" in caplog.text


def test_warm_prefetch_block_is_unchanged_and_not_a_timeout(monkeypatch) -> None:
    class Emb:
        async def embed_text(self, _text, *, as_query: bool = False):
            return [0.1, 0.2, 0.3]

    class Store:
        hnsw_ef_search = 100

        async def vector_search(self, _lit, _k, agent_identity=None):
            return [{
                "id": "conv_7",
                "src": "conversation",
                "similarity": 0.9,
                "content": "Acme uses Postgres.",
                "session_id": "s",
            }]

    async def fake_ainit(self) -> None:
        _arm(self, _Pool(), Store())

    monkeypatch.setattr(
        "hermes_memory.provider.get_shared_embedder", lambda **_kwargs: Emb()
    )
    monkeypatch.setattr(HybridAgeMemoryProvider, "_ainit", fake_ainit)
    provider = HybridAgeMemoryProvider(config=_config(prefetch_timeout_s=2.0))
    try:
        provider.initialize("sess-warm")
        first = provider.prefetch("what does Acme use?")
        second = provider.prefetch("what does Acme use?")
    finally:
        _stop(provider)

    assert first == second
    assert "Acme uses Postgres." in first
    assert getattr(provider, "prefetch_timeouts", 0) == 0
    assert getattr(provider, "last_prefetch_outcome", "") == "ok"


@pytest.mark.asyncio
async def test_empty_recall_is_not_counted_as_a_timeout() -> None:
    class Emb:
        async def embed_text(self, _text, *, as_query: bool = False):
            return [0.1, 0.2, 0.3]

    class Store:
        hnsw_ef_search = 100

        async def vector_search(self, _lit, _k, agent_identity=None):
            return []

    provider = HybridAgeMemoryProvider.__new__(HybridAgeMemoryProvider)
    provider.config = _config(prefetch_timeout_s=2.0)
    provider.embedder = Emb()
    provider.store = Store()
    provider._agent_identity = "agent"
    provider._recent_topics = []
    provider._recent_turns = []
    provider._shadow_hook = None

    block = await provider._aprefetch("nothing stored")

    assert block == ""
    assert getattr(provider, "prefetch_timeouts", 0) == 0
    assert getattr(provider, "last_prefetch_outcome", "") == "empty"


def test_concurrent_first_embeds_share_one_model_load(monkeypatch) -> None:
    from hermes_memory.embed import Embedder

    calls: list[str] = []
    release = threading.Event()

    class FakeTextEmbedding:
        def __init__(self, model_name: str) -> None:
            calls.append(model_name)
            assert release.wait(timeout=2)

        def embed(self, texts):
            return [[0.0] * 768 for _ in texts]

    monkeypatch.setattr("fastembed.TextEmbedding", FakeTextEmbedding)
    embedder = Embedder("", "nomic-embed-text", 768)
    errors: list[BaseException] = []

    def load(text: str) -> None:
        try:
            embedder._embed_local_sync([text])
        except BaseException as exc:  # noqa: BLE001 — surface thread failures
            errors.append(exc)

    first = threading.Thread(target=load, args=("one",))
    first.start()
    deadline = time.perf_counter() + 1
    while not calls and time.perf_counter() < deadline:
        time.sleep(0.01)
    second = threading.Thread(target=load, args=("two",))
    second.start()
    time.sleep(0.1)
    try:
        assert calls == ["nomic-ai/nomic-embed-text-v1.5"]
    finally:
        release.set()
        first.join(timeout=2)
        second.join(timeout=2)
    assert not errors
    assert calls == ["nomic-ai/nomic-embed-text-v1.5"]
