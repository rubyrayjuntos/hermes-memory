"""Bounded in-memory memo in front of live embeds, and live-embed counts by kind."""
from __future__ import annotations

import asyncio
import json

import pytest
from scripts.lme_embed_cache import CacheFirstEmbedder, EmbedCache, LiveMemo, build_cache

from hermes_memory.embed import Embedder


def _inner(counter):
    emb = Embedder(url="", model="nomic-embed-text")

    def _sync(texts):
        counter.extend(texts)
        return [None if "FAIL" in t else [float(len(t) % 7)] * 768 for t in texts]

    emb._embed_local_sync = _sync  # type: ignore[method-assign]
    return emb


@pytest.fixture
def empty_cache(tmp_path):
    build_cache(["seed text"], _inner([]), tmp_path / "c")
    return EmbedCache.load(tmp_path / "c")


def test_memo_is_a_bounded_lru():
    memo = LiveMemo(2)
    memo.put(b"a", [1.0])
    memo.put(b"b", [2.0])
    assert memo.get(b"a") == [1.0]  # a becomes most recent
    memo.put(b"c", [3.0])  # evicts b
    assert memo.get(b"b") is None
    assert memo.get(b"a") == [1.0] and memo.get(b"c") == [3.0]
    s = memo.stats()
    assert s["size"] == 2 and s["max_size"] == 2 and s["evictions"] == 1
    assert s["hits"] == 3 and s["misses"] == 1


def test_disabled_memo_stores_nothing():
    memo = LiveMemo(0)
    memo.put(b"a", [1.0])
    assert memo.get(b"a") is None and memo.stats()["size"] == 0


def test_repeated_live_texts_hit_the_memo_and_skip_the_live_embedder(empty_cache):
    calls: list[str] = []
    w = CacheFirstEmbedder(_inner(calls), empty_cache, memo=LiveMemo(100))
    first = asyncio.run(w.embed_texts(["Lisbon", "pottery"]))
    second = asyncio.run(w.embed_texts(["pottery", "Lisbon", "new label"]))
    assert second[0] == first[1] and second[1] == first[0]
    assert calls == ["search_document: Lisbon", "search_document: pottery",
                     "search_document: new label"]
    st = w.stats()
    assert st["misses"] == 5 and st["live_calls"] == 2
    assert st["memo"]["hits"] == 2 and st["memo"]["misses"] == 3


def test_failed_embeds_are_never_memoised(empty_cache):
    calls: list[str] = []
    w = CacheFirstEmbedder(_inner(calls), empty_cache, memo=LiveMemo(10))
    assert asyncio.run(w.embed_texts(["FAIL me"])) == [None]
    assert asyncio.run(w.embed_texts(["FAIL me"])) == [None]
    assert len(calls) == 2
    assert w.stats()["live_failed"] == 2


def test_query_and_document_payloads_do_not_share_memo_entries(empty_cache):
    calls: list[str] = []
    w = CacheFirstEmbedder(_inner(calls), empty_cache, memo=LiveMemo(10))
    asyncio.run(w.embed_text("same", as_query=False))
    asyncio.run(w.embed_text("same", as_query=True))
    assert calls == ["search_document: same", "search_query: same"]


def test_live_embeds_are_counted_by_kind_from_the_calling_task(empty_cache):
    w = CacheFirstEmbedder(_inner([]), empty_cache, memo=LiveMemo(0))

    async def awrite_drain_turn():
        await w.embed_text("a turn that missed")

    async def awrite_drain_nouns():
        await w.embed_texts(["noun one", "noun two"])

    async def extraction_loop():
        await w.embed_texts(["claim one"])

    async def other():
        await w.embed_texts(["something else"])

    async def run():
        for fn in (awrite_drain_turn, awrite_drain_nouns, extraction_loop, other):
            await asyncio.create_task(fn())

    asyncio.run(run())
    kinds = w.stats()["live_by_kind"]
    assert kinds == {"turn": 1, "noun_label": 2, "claim": 1, "other": 1}
    json.dumps(w.stats())
