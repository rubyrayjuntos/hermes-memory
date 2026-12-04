"""Hash-keyed embedding cache for the LongMemEval ingest (no raw text, same vectors).

These tests never download a model: the in-process backend is replaced by a
deterministic function of the exact payload the live Embedder sends, so the
cache must reproduce the live path's prefixing and ordering to pass. Set
LME_REAL_EMBED_TEST=1 to repeat the equivalence check with real fastembed.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
from pathlib import Path

import pytest
from scripts.lme_embed_cache import (
    MAX_CONTENT_CHARS,
    CacheFirstEmbedder,
    EmbedCache,
    build_cache,
    cache_key,
    install_cache_embedder,
    iter_landable_texts,
)

from hermes_memory.embed import Embedder

TEXTS = [
    "I moved to Lisbon in March and started a pottery class on Tuesdays.",
    "My sister's birthday is on the 14th; I bought her a blue scarf.",
    "Remind me which camera I said I was returning to the store?",
    "x" * (MAX_CONTENT_CHARS + 500),
]


def _fake_vec(payload: str, dim: int = 768) -> list[float]:
    seed = hashlib.sha256(payload.encode("utf-8")).digest()
    vals = [((seed[i % 32] + i * 7) % 251) / 251.0 - 0.5 for i in range(dim)]
    norm = math.sqrt(sum(v * v for v in vals))
    return [v / norm for v in vals]


class _Spy:
    def __init__(self):
        self.payloads: list[str] = []
        self.calls: list[list[str]] = []


def _fake_embedder(spy: _Spy | None = None) -> Embedder:
    emb = Embedder(url="", model="nomic-embed-text", dim=768)

    def _sync(texts):
        if spy is not None:
            spy.payloads.extend(texts)
            spy.calls.append(list(texts))
        return [_fake_vec(t) for t in texts]

    emb._embed_local_sync = _sync  # type: ignore[method-assign]
    return emb


def _cos(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def _dataset() -> list[dict]:
    return [
        {
            "question_id": "qa",
            "haystack_session_ids": ["s1", "s2"],
            "haystack_dates": ["2023/05/20 (Sat) 02:21", "2023/05/21 (Sun) 03:00"],
            "haystack_sessions": [
                [{"role": "user", "content": TEXTS[0]}, {"role": "assistant", "content": TEXTS[1]}],
                [{"role": "user", "content": ""}, {"role": "user", "content": TEXTS[3]}],
            ],
        },
        {
            "question_id": "qb",
            "haystack_session_ids": ["s1"],
            "haystack_dates": ["2023/05/20 (Sat) 02:21"],
            "haystack_sessions": [
                [{"role": "user", "content": TEXTS[0]}, {"role": "user", "content": TEXTS[2]}],
            ],
        },
    ]


def test_landable_texts_match_the_provider_truncation_and_skip_empty():
    texts = list(iter_landable_texts(_dataset()))
    assert "" not in texts
    assert all(len(t) <= MAX_CONTENT_CHARS for t in texts)
    assert texts.count(TEXTS[0]) == 2  # duplicates are kept here; the cache dedupes
    only_b = list(iter_landable_texts(_dataset(), question_ids={"qb"}))
    assert only_b == [TEXTS[0], TEXTS[2]]


def test_cache_key_depends_on_model_and_exact_payload():
    a = cache_key("nomic-ai/nomic-embed-text-v1.5", "search_document: hi")
    assert a == cache_key("nomic-ai/nomic-embed-text-v1.5", "search_document: hi")
    assert a != cache_key("nomic-ai/nomic-embed-text-v1.5", "search_query: hi")
    assert a != cache_key("other-model", "search_document: hi")
    assert len(a) == 32


def test_cached_vectors_are_cosine_equivalent_to_the_live_embedder(tmp_path):
    texts = list(iter_landable_texts(_dataset()))
    manifest = build_cache(texts, _fake_embedder(), tmp_path / "cache", batch_size=2)
    assert manifest["count"] == len(set(texts))
    assert manifest["precision"] == "fp32"
    assert manifest["device"] == "cpu"
    cache = EmbedCache.load(tmp_path / "cache")
    assert cache.sha256 == manifest["content_sha256"]

    live = _fake_embedder()
    spy = _Spy()
    wrapped = CacheFirstEmbedder(_fake_embedder(spy), cache)
    for text in set(texts):
        want = asyncio.run(live.embed_text(text))
        got = asyncio.run(wrapped.embed_text(text))
        assert got is not None and want is not None
        assert _cos(got, want) >= 0.99999
    assert spy.payloads == []  # every turn text was a hit
    assert wrapped.stats()["hits"] == len(set(texts))
    assert wrapped.stats()["misses"] == 0


def test_misses_fall_through_to_the_live_embedder_and_are_counted(tmp_path):
    build_cache([TEXTS[0]], _fake_embedder(), tmp_path / "cache")
    spy = _Spy()
    wrapped = CacheFirstEmbedder(_fake_embedder(spy), EmbedCache.load(tmp_path / "cache"))
    out = asyncio.run(wrapped.embed_texts([TEXTS[0], "pottery", "", "Lisbon"]))
    assert out[2] is None
    assert out[1] == pytest.approx(_fake_vec("search_document: pottery"))
    assert spy.payloads == ["search_document: pottery", "search_document: Lisbon"]
    stats = wrapped.stats()
    assert stats["hits"] == 1 and stats["misses"] == 2
    assert stats["cache_sha256"] == EmbedCache.load(tmp_path / "cache").sha256
    # Query-side prefixes never hit document vectors.
    asyncio.run(wrapped.embed_text(TEXTS[0], as_query=True))
    assert spy.payloads[-1] == "search_query: " + TEXTS[0]


def test_cache_files_hold_no_raw_text(tmp_path):
    texts = list(iter_landable_texts(_dataset()))
    build_cache(texts, _fake_embedder(), tmp_path / "cache", batch_size=1)
    blobs = b"".join(p.read_bytes() for p in (tmp_path / "cache").rglob("*") if p.is_file())
    for text in texts:
        for needle in (text[:40], text[-40:]):
            assert needle.encode("utf-8") not in blobs
    manifest = json.loads((tmp_path / "cache" / "manifest.json").read_text())
    assert set(manifest) >= {"format", "model_id", "dim", "count", "device", "precision",
                             "content_sha256"}


def test_build_resumes_without_re_embedding_finished_parts(tmp_path):
    spy = _Spy()
    build_cache(TEXTS[:2], _fake_embedder(spy), tmp_path / "cache", batch_size=1)
    first = len(spy.payloads)
    build_cache(TEXTS[:3], _fake_embedder(spy), tmp_path / "cache", batch_size=1)
    assert len(spy.payloads) == first + 1
    assert EmbedCache.load(tmp_path / "cache").count == 3


def test_tampered_cache_is_refused(tmp_path):
    build_cache(TEXTS[:2], _fake_embedder(), tmp_path / "cache")
    vectors = tmp_path / "cache" / "vectors.npy"
    data = bytearray(vectors.read_bytes())
    data[-1] ^= 0xFF
    vectors.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="sha256"):
        EmbedCache.load(tmp_path / "cache")


class _Provider:
    def __init__(self, embedder):
        self.embedder = embedder


def test_install_wraps_once_and_refuses_a_remote_or_different_model(tmp_path):
    build_cache(TEXTS[:1], _fake_embedder(), tmp_path / "cache")
    cache = EmbedCache.load(tmp_path / "cache")
    provider = _Provider(_fake_embedder())
    first = install_cache_embedder(provider, cache)
    assert provider.embedder is first
    assert install_cache_embedder(provider, cache) is first
    remote = _Provider(Embedder(url="http://127.0.0.1:11434/v1", model="nomic-embed-text"))
    with pytest.raises(SystemExit, match="in-process"):
        install_cache_embedder(remote, cache)
    other = _Provider(Embedder(url="", model="BAAI/bge-small-en-v1.5", dim=768))
    with pytest.raises(SystemExit, match="model"):
        install_cache_embedder(other, cache)


def test_cache_output_directory_is_gitignored():
    repo = Path(__file__).resolve().parents[1]
    text = (repo / ".gitignore").read_text()
    assert "docs/evals/longmemeval/500_run/artifacts/**" in text
    from scripts.lme_embed_cache import DEFAULT_CACHE_DIR

    rel = DEFAULT_CACHE_DIR.resolve().relative_to(repo)
    assert str(rel).startswith("docs/evals/longmemeval/500_run/artifacts/")
    assert "committed" not in rel.parts


@pytest.mark.skipif(os.environ.get("LME_REAL_EMBED_TEST") != "1",
                    reason="set LME_REAL_EMBED_TEST=1 to load the real fastembed model")
def test_real_fastembed_cache_matches_live(tmp_path):
    texts = TEXTS[:3]
    build_cache(texts, Embedder(url="", model="nomic-embed-text"), tmp_path / "cache")
    wrapped = CacheFirstEmbedder(Embedder(url="", model="nomic-embed-text"),
                                 EmbedCache.load(tmp_path / "cache"))
    live = Embedder(url="", model="nomic-embed-text")
    for text in texts:
        assert _cos(asyncio.run(wrapped.embed_text(text)), asyncio.run(live.embed_text(text))) >= 0.99999
    assert wrapped.stats()["misses"] == 0


def test_long_texts_are_batched_under_a_padded_size_budget(tmp_path):
    texts = [f"short {i}" for i in range(20)] + ["y" * 6000 + str(i) for i in range(6)]
    spy = _Spy()
    build_cache(texts, _fake_embedder(spy), tmp_path / "cache", batch_size=64,
                max_batch_chars=13000)
    for call in spy.calls:
        assert len(call) * max(len(t) for t in call) <= 13000 or len(call) == 1
    assert sum(len(c) for c in spy.calls) == len(texts)
    assert max(len(c) for c in spy.calls) > 1
