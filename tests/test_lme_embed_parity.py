"""CUDA-vs-CPU vector parity report (cosine stats), no raw text in the output."""
from __future__ import annotations

import json
import math

import pytest
from scripts.lme_embed_cache import build_cache
from scripts.lme_embed_parity import compare_cache_to_live, cosine_stats, sample_texts

from hermes_memory.embed import Embedder


def test_cosine_stats_of_identical_and_perturbed_vectors():
    a = [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
    stats = cosine_stats(a, a)
    assert stats["n"] == 3 and stats["min"] == pytest.approx(1.0) and stats["mean"] == pytest.approx(1.0)
    assert stats["max_abs_diff"] == 0.0
    b = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]
    stats = cosine_stats(a, b)
    assert stats["min"] == pytest.approx(math.cos(math.pi / 4))
    assert stats["below_0_9999"] == 1 and stats["below_0_999"] == 1
    assert set(stats) >= {"n", "min", "p01", "p05", "median", "mean", "max_abs_diff",
                          "below_0_99999", "below_0_9999", "below_0_999"}


def test_cosine_stats_requires_matching_lengths_and_data():
    with pytest.raises(ValueError):
        cosine_stats([[1.0]], [[1.0], [2.0]])
    with pytest.raises(ValueError):
        cosine_stats([], [])


def test_sampling_is_seeded_and_unique():
    texts = [f"turn {i}" for i in range(100)] + ["turn 1"]
    a = sample_texts(texts, 10, seed=7)
    assert a == sample_texts(texts, 10, seed=7)
    assert len(set(a)) == 10 and a != sample_texts(texts, 10, seed=8)
    assert len(sample_texts(texts[:3], 10, seed=1)) == 3


def _emb(scale):
    e = Embedder(url="", model="nomic-embed-text")
    e._embed_local_sync = lambda texts: [[(len(t) % 5 + 1.0) * scale] + [0.5] * 767 for t in texts]  # type: ignore[method-assign]
    return e


def test_compare_cache_to_live_reports_stats_and_holds_no_text(tmp_path):
    texts = [f"parity turn text number {i} " * 3 for i in range(12)]
    build_cache(texts, _emb(1.0), tmp_path / "c")
    report = compare_cache_to_live(texts + ["not cached at all"], tmp_path / "c", _emb(1.0),
                                   sample=8, seed=3, live_label="cpu")
    assert report["compared"] == 8 and report["not_in_cache"] >= 0
    assert report["cosine"]["min"] == pytest.approx(1.0)
    assert report["cache_device"] == "cpu" and report["live_label"] == "cpu"
    blob = json.dumps(report)
    assert "parity turn text" not in blob
    drift = compare_cache_to_live(texts, tmp_path / "c", _emb(2.0), sample=8, seed=3, live_label="cpu")
    assert drift["cosine"]["min"] < 1.0
