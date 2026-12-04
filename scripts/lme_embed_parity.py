"""CUDA-vs-CPU embedding parity: cosine statistics on a seeded sample.

Answers "do vectors built on the GPU match what the CPU embedder produces?" so a cache
built with ``lme_embed_cache.py --device cuda`` can be trusted next to CPU live embeds.

Two modes (both print and optionally save a JSON report with numbers only, no text):

    # compare an existing cache against a fresh CPU embed of the same turn texts
    python scripts/lme_embed_parity.py --dataset "$LME_DATASET_PATH" --cache artifacts/embed_cache

    # no cache: embed the sample on CUDA and on CPU in this process (needs fastembed-gpu)
    python scripts/lme_embed_parity.py --dataset "$LME_DATASET_PATH" --cuda

CPU embeds are forced onto the CPU execution provider. The sample is seeded and unique.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT / "src", REPO_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from scripts.lme_embed_cache import (  # noqa: E402
    EmbedCache,
    _cuda_embedder,
    _padded_batches,
    cache_key,
    force_cpu_embedder,
    iter_landable_texts,
)

from hermes_memory.embed import Embedder  # noqa: E402


def _pct(sorted_vals: np.ndarray, q: float) -> float:
    return float(sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))])


def cosine_stats(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> dict:
    """Per-pair cosine similarity summary (plain floats/ints, JSON-ready)."""
    if len(a) != len(b) or not a:
        raise ValueError("need two equal-length, non-empty vector lists")
    x = np.asarray(a, dtype=np.float64)
    y = np.asarray(b, dtype=np.float64)
    denom = np.linalg.norm(x, axis=1) * np.linalg.norm(y, axis=1)
    cos = np.sort(np.where(denom > 0, np.einsum("ij,ij->i", x, y) / np.where(denom > 0, denom, 1), 0.0))
    return {
        "n": int(len(cos)),
        "min": float(cos[0]),
        "p01": _pct(cos, 0.01),
        "p05": _pct(cos, 0.05),
        "median": float(cos[len(cos) // 2]),
        "mean": float(cos.mean()),
        "max_abs_diff": float(np.abs(x - y).max()),
        "below_0_99999": int((cos < 0.99999).sum()),
        "below_0_9999": int((cos < 0.9999).sum()),
        "below_0_999": int((cos < 0.999).sum()),
    }


def sample_texts(texts: Iterable[str], n: int, *, seed: int) -> List[str]:
    unique = sorted({t for t in texts if t and t.strip()})
    rng = random.Random(seed)
    return rng.sample(unique, min(n, len(unique)))


def _embed_batched(embedder: Any, texts: Sequence[str], *, batch: int = 16,
                   max_chars: int = 24000) -> List[Optional[List[float]]]:
    """Length-sorted, padded-budget batches: one big batch of long turns can OOM."""
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out: List[Optional[List[float]]] = [None] * len(texts)
    for chunk in _padded_batches([(i, texts[i]) for i in order], batch, max_chars):
        vecs = asyncio.run(embedder.embed_texts([t for _, t in chunk]))
        for (i, _), v in zip(chunk, vecs):
            out[i] = v
    return out


def compare_cache_to_live(texts: Iterable[str], cache_dir: Path | str, live: Any, *,
                          sample: int, seed: int, live_label: str) -> dict:
    cache = EmbedCache.load(cache_dir)
    cached, missing = [], 0
    for t in sorted({t for t in texts if t and t.strip()}):
        key = cache_key(cache.model_id, live._nomic_prefix(t, as_query=False))
        if cache.has(key):
            cached.append(t)
        else:
            missing += 1
    chosen = sample_texts(cached, sample, seed=seed)
    if not chosen:
        raise SystemExit("no sampled turn text is in the cache; nothing to compare")
    live_vecs = _embed_batched(live, chosen)
    cache_vecs = [cache.get(cache_key(cache.model_id, live._nomic_prefix(t, as_query=False)))
                  for t in chosen]
    pairs = [(c, v) for c, v in zip(cache_vecs, live_vecs) if c is not None and v is not None]
    return {
        "mode": "cache_vs_live",
        "compared": len(pairs),
        "not_in_cache": missing,
        "seed": seed,
        "cache_sha256": cache.sha256,
        "cache_device": cache.manifest.get("device"),
        "cache_precision": cache.manifest.get("precision"),
        "live_label": live_label,
        "cosine": cosine_stats([c for c, _ in pairs], [v for _, v in pairs]),
    }


def compare_devices(texts: Iterable[str], cuda: Any, cpu: Any, *, sample: int, seed: int) -> dict:
    chosen = sample_texts(texts, sample, seed=seed)
    a = _embed_batched(cuda, chosen)
    b = _embed_batched(cpu, chosen)
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    return {"mode": "cuda_vs_cpu", "compared": len(pairs), "seed": seed,
            "cosine": cosine_stats([x for x, _ in pairs], [y for _, y in pairs])}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--only", help="JSON with question_ids to draw the sample from")
    ap.add_argument("--cache", help="embed cache directory to check against a CPU embed")
    ap.add_argument("--cuda", action="store_true", help="fresh CUDA vs fresh CPU, no cache")
    ap.add_argument("--sample", type=int, default=500)
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--model", default="nomic-embed-text")
    ap.add_argument("--out", help="write the JSON report here (numbers only)")
    args = ap.parse_args(argv)
    if bool(args.cache) == bool(args.cuda):
        ap.error("choose exactly one of --cache DIR or --cuda")
    dataset = json.loads(Path(args.dataset).read_text())
    ids = set(json.loads(Path(args.only).read_text())["question_ids"]) if args.only else None
    texts = list(iter_landable_texts(dataset, ids))
    cpu = Embedder(url="", model=args.model)
    force_cpu_embedder(cpu)
    if args.cache:
        report = compare_cache_to_live(texts, args.cache, cpu, sample=args.sample, seed=args.seed,
                                       live_label="cpu")
    else:
        report = compare_devices(texts, _cuda_embedder(args.model), cpu, sample=args.sample,
                                 seed=args.seed)
    print(json.dumps(report, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
