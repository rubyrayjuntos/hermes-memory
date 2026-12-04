"""Hash-keyed embedding cache for the LongMemEval 500 ingest.

Why: the profile in ``docs/evals/longmemeval/ingest_timing_profile.json`` puts
in-process embedding at 62-76% of ingest wall time, and the 500 haystacks hold
241,342 landable turns but only 186,603 unique turn texts. This script embeds
each unique turn text once, with the same ``Embedder`` the provider uses, and
stores ``sha256(model_id NUL payload) -> float32 vector``. The ingest then
installs :class:`CacheFirstEmbedder` as ``provider.embedder``: the production
write path is unchanged, only the arithmetic for an already-seen payload is
skipped. Misses (noun labels, fact texts, anything new) go to the live
embedder and are counted.

The cache holds digests and floats only, never text, and lives under the
gitignored ``500_run/artifacts/`` tree.

Usage (repo root)::

    python scripts/lme_embed_cache.py --dataset "$LME_DATASET_PATH"
    python scripts/lme_embed_cache.py --dataset ... --only docs/evals/longmemeval/500_run/profile_8_questions.json
    python scripts/lme_embed_cache.py --dataset ... --device cuda   # labelled option, fp32
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, List, Optional, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from hermes_memory.embed import Embedder, resolve_local_model_id  # noqa: E402
from hermes_memory.turn_filter import _is_noise  # noqa: E402

CACHE_FORMAT = 1
# provider.sync_turn stores and embeds content[:8000].
MAX_CONTENT_CHARS = 8000
DEFAULT_CACHE_DIR = (
    REPO_ROOT / "docs" / "evals" / "longmemeval" / "500_run" / "artifacts" / "embed_cache"
)
_KEY_BYTES = 32


def cache_key(model_id: str, payload: str) -> bytes:
    """Digest of the exact string the embedder receives (prefix included)."""
    return hashlib.sha256(f"{model_id}\x00{payload}".encode("utf-8")).digest()


def embedder_model_id(embedder: Any) -> str:
    return resolve_local_model_id(str(getattr(embedder, "model", "") or ""))


def iter_landable_texts(dataset: Sequence[dict], question_ids: Optional[set] = None) -> Iterator[str]:
    """Turn texts exactly as ``sync_turn`` enqueues them (non-empty, not noise, truncated)."""
    for q in dataset:
        if question_ids is not None and q.get("question_id") not in question_ids:
            continue
        for session in q.get("haystack_sessions") or []:
            for turn in session:
                role = turn.get("role", "user")
                content = turn.get("content", "") or ""
                if not content or _is_noise(content, role=role):
                    continue
                yield content[:MAX_CONTENT_CHARS]


def _sha256_files(*paths: Path) -> str:
    h = hashlib.sha256()
    for path in paths:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


class EmbedCache:
    """Read side: digest -> row in a float32 matrix."""

    def __init__(self, keys: np.ndarray, vectors: np.ndarray, manifest: dict):
        self.manifest = manifest
        self.model_id = str(manifest["model_id"])
        self.dim = int(manifest["dim"])
        self.sha256 = str(manifest["content_sha256"])
        self._vectors = vectors
        self._index = {bytes(k): i for i, k in enumerate(keys)}

    @property
    def count(self) -> int:
        return len(self._index)

    @classmethod
    def load(cls, directory: Path | str) -> "EmbedCache":
        d = Path(directory)
        manifest = json.loads((d / "manifest.json").read_text())
        if int(manifest.get("format", 0)) != CACHE_FORMAT:
            raise ValueError(f"unsupported cache format {manifest.get('format')}")
        keys_p, vecs_p = d / "keys.npy", d / "vectors.npy"
        actual = _sha256_files(keys_p, vecs_p)
        if actual != manifest.get("content_sha256"):
            raise ValueError("embed cache sha256 does not match manifest; rebuild it")
        keys = np.load(keys_p)
        vectors = np.load(vecs_p, mmap_mode="r")
        if keys.shape[0] != vectors.shape[0] or vectors.shape[1] != int(manifest["dim"]):
            raise ValueError("embed cache shape does not match manifest")
        return cls(keys, vectors, manifest)

    def get(self, key: bytes) -> Optional[List[float]]:
        row = self._index.get(key)
        if row is None:
            return None
        return np.asarray(self._vectors[row], dtype=np.float32).tolist()


class CacheFirstEmbedder:
    """Drop-in for ``provider.embedder``: cache hit, else the live embedder."""

    def __init__(self, inner: Any, cache: EmbedCache):
        self._inner = inner
        self._cache = cache
        self.hits = 0
        self.misses = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def inner(self) -> Any:
        return self._inner

    async def embed_text(self, text: str, *, as_query: bool = False) -> Optional[List[float]]:
        if not text or not text.strip():
            return None
        out = await self.embed_texts([text], as_query=as_query)
        return out[0] if out else None

    async def embed_texts(self, texts: Sequence[str], *, as_query: bool = False) -> List[Optional[List[float]]]:
        out: List[Optional[List[float]]] = [None] * len(texts)
        miss_idx: List[int] = []
        model_id = self._cache.model_id
        for i, text in enumerate(texts):
            if not text or not str(text).strip():
                continue
            payload = self._inner._nomic_prefix(str(text), as_query=as_query)
            vec = self._cache.get(cache_key(model_id, payload))
            if vec is None:
                miss_idx.append(i)
            else:
                out[i] = vec
                self.hits += 1
        if miss_idx:
            self.misses += len(miss_idx)
            fresh = await self._inner.embed_texts([texts[i] for i in miss_idx], as_query=as_query)
            for i, vec in zip(miss_idx, fresh):
                out[i] = vec
        return out

    def stats(self) -> dict:
        return {
            "cache_sha256": self._cache.sha256,
            "cache_count": self._cache.count,
            "device": self._cache.manifest.get("device"),
            "precision": self._cache.manifest.get("precision"),
            "hits": self.hits,
            "misses": self.misses,
        }


def install_cache_embedder(provider: Any, cache: EmbedCache) -> CacheFirstEmbedder:
    """Wrap ``provider.embedder`` once. Refuses a cache built for another embedder."""
    current = provider.embedder
    if isinstance(current, CacheFirstEmbedder):
        return current
    if current is None:
        raise SystemExit("refusing embed cache: provider has no embedder yet (initialize first)")
    if not getattr(current, "_local", False):
        raise SystemExit("refusing embed cache: the live embedder is not the in-process fastembed one")
    model_id = embedder_model_id(current)
    if model_id != cache.model_id:
        raise SystemExit(f"refusing embed cache: model {cache.model_id} != live model {model_id}")
    if int(getattr(current, "dim", cache.dim)) != cache.dim:
        raise SystemExit("refusing embed cache: dimension mismatch")
    wrapped = CacheFirstEmbedder(current, cache)
    provider.embedder = wrapped
    return wrapped


def _write_part(parts_dir: Path, n: int, keys: List[bytes], vecs: List[List[float]]) -> None:
    tmp = parts_dir / f"part-{n:06d}.tmp.npz"
    np.savez(tmp, keys=np.frombuffer(b"".join(keys), dtype=np.uint8).reshape(-1, _KEY_BYTES),
             vectors=np.asarray(vecs, dtype=np.float32))
    tmp.rename(parts_dir / f"part-{n:06d}.npz")


def _padded_batches(ordered: List[tuple], batch_size: int, max_chars: int) -> Iterator[List[tuple]]:
    """Length-sorted batches whose padded size (count x longest) stays under max_chars.

    Attention memory grows with batch x length^2; one batch of 64 long turns
    can exhaust RAM, so long texts go in small batches (at least one each).
    """
    batch: List[tuple] = []
    for item in ordered:
        longest = max([len(item[1])] + [len(t) for _, t in batch])
        if batch and (len(batch) >= max(1, batch_size) or (len(batch) + 1) * longest > max_chars):
            yield batch
            batch = []
        batch.append(item)
    if batch:
        yield batch


def build_cache(
    texts: Iterable[str],
    embedder: Any,
    out_dir: Path | str,
    *,
    batch_size: int = 64,
    max_batch_chars: int = 24000,
    device: str = "cpu",
    dataset_sha256: Optional[str] = None,
    selection: str = "all",
    progress: Any = None,
) -> dict:
    """Embed each unique payload once. Resumable: finished parts are kept."""
    out = Path(out_dir)
    parts_dir = out / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    model_id = embedder_model_id(embedder)
    dim = int(getattr(embedder, "dim", 768))

    done: set[bytes] = set()
    part_files = sorted(parts_dir.glob("part-[0-9]*.npz"))
    part_files = [p for p in part_files if ".tmp" not in p.name]
    for p in part_files:
        with np.load(p) as z:
            done.update(bytes(k) for k in z["keys"])

    todo: dict[bytes, str] = {}
    for text in texts:
        if not text or not text.strip():
            continue
        key = cache_key(model_id, embedder._nomic_prefix(text, as_query=False))
        if key not in done and key not in todo:
            todo[key] = text
    # Length-sorted batches waste less padding.
    ordered = sorted(todo.items(), key=lambda kv: len(kv[1]))
    next_part = len(part_files)
    import asyncio

    finished = 0
    for chunk in _padded_batches(ordered, batch_size, max_batch_chars):
        vecs = asyncio.run(embedder.embed_texts([t for _, t in chunk]))
        keep_k, keep_v = [], []
        for (key, _), vec in zip(chunk, vecs):
            if vec is not None and len(vec) == dim:
                keep_k.append(key)
                keep_v.append(vec)
        if keep_k:
            _write_part(parts_dir, next_part, keep_k, keep_v)
            next_part += 1
        finished += len(chunk)
        if progress is not None:
            progress(finished, len(ordered))

    all_keys: List[np.ndarray] = []
    all_vecs: List[np.ndarray] = []
    for p in sorted(x for x in parts_dir.glob("part-[0-9]*.npz") if ".tmp" not in x.name):
        with np.load(p) as z:
            all_keys.append(z["keys"])
            all_vecs.append(z["vectors"])
    keys = np.concatenate(all_keys) if all_keys else np.zeros((0, _KEY_BYTES), dtype=np.uint8)
    vectors = np.concatenate(all_vecs) if all_vecs else np.zeros((0, dim), dtype=np.float32)
    np.save(out / "keys.npy", keys)
    np.save(out / "vectors.npy", vectors.astype(np.float32))
    manifest = {
        "format": CACHE_FORMAT,
        "model_id": model_id,
        "dim": dim,
        "count": int(keys.shape[0]),
        "device": device,
        "precision": "fp32",
        "key": "sha256(model_id NUL search_document-prefixed payload)",
        "dataset_sha256": dataset_sha256 or "not recorded",
        "selection": selection,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "content_sha256": _sha256_files(out / "keys.npy", out / "vectors.npy"),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def _cuda_embedder(model: str) -> Embedder:
    """Labelled GPU option: same ONNX model, fp32, CUDA execution provider."""
    import onnxruntime as ort  # type: ignore[import-untyped]

    if "CUDAExecutionProvider" not in ort.get_available_providers():
        raise SystemExit(
            "CUDAExecutionProvider is not available. Install fastembed-gpu "
            "(onnxruntime-gpu) in a separate venv; no silent CPU fallback."
        )
    from fastembed import TextEmbedding

    emb = Embedder(url="", model=model)
    emb._fe = TextEmbedding(model_name=embedder_model_id(emb), providers=["CUDAExecutionProvider"])
    return emb


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", required=True, help="longmemeval_s_cleaned.json")
    ap.add_argument("--out", default=str(DEFAULT_CACHE_DIR))
    ap.add_argument("--only", help="JSON file with question_ids (e.g. profile_8_questions.json)")
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--max-batch-chars", type=int, default=24000,
                    help="cap on batch count x longest text (bounds attention memory)")
    ap.add_argument("--device", choices=("cpu", "cuda"), default="cpu",
                    help="cuda is a labelled option (fp32 CUDA EP); cpu matches production")
    ap.add_argument("--model", default="nomic-embed-text")
    args = ap.parse_args(argv)

    out = Path(args.out).resolve()
    if "committed" in out.parts:
        raise SystemExit("refusing: the embed cache never goes under artifacts/committed")
    dataset_path = Path(args.dataset)
    dataset = json.loads(dataset_path.read_text())
    ids = None
    selection = "all"
    if args.only:
        ids = set(json.loads(Path(args.only).read_text())["question_ids"])
        selection = f"question_ids from {Path(args.only).name} ({len(ids)})"
    texts = list(iter_landable_texts(dataset, ids))
    embedder = _cuda_embedder(args.model) if args.device == "cuda" else Embedder(url="", model=args.model)
    t0 = time.monotonic()

    def _progress(n: int, total: int) -> None:
        if n == total or n // 2000 != getattr(_progress, "last", 0):
            _progress.last = n // 2000  # type: ignore[attr-defined]
            rate = n / max(time.monotonic() - t0, 1e-9)
            print(f"embedded {n}/{total} new unique texts ({rate:.1f}/s)", flush=True)

    manifest = build_cache(
        texts, embedder, out, batch_size=args.batch_size,
        max_batch_chars=args.max_batch_chars, device=args.device,
        dataset_sha256=_sha256_files(dataset_path), selection=selection, progress=_progress,
    )
    print(json.dumps({k: manifest[k] for k in ("count", "device", "precision", "content_sha256")}))
    print(f"landable turn occurrences: {len(texts)}; elapsed {time.monotonic() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
