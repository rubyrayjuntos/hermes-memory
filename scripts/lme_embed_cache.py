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
    python scripts/lme_embed_cache.py --dataset ... --device cuda   # one GPU process, fp32
    python scripts/lme_embed_cache.py --dataset ... --check          # coverage preflight
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, List, MutableMapping, Optional, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from hermes_memory.embed import (  # noqa: E402
    Embedder,
    _shared_embedder_cache,
    get_shared_embedder,
    is_local_embed_url,
    resolve_local_model_id,
)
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

    def has(self, key: bytes) -> bool:
        return key in self._index

    def get(self, key: bytes) -> Optional[List[float]]:
        row = self._index.get(key)
        if row is None:
            return None
        return np.asarray(self._vectors[row], dtype=np.float32).tolist()


class LiveMemo:
    """Bounded LRU of live-embed results (payload digest -> float32 vector).

    Noun labels repeat heavily across turns, and the same payload always gives the
    same vector, so a repeat never needs the live embedder. Failed (None) results
    are never stored. ~3 KB per entry.
    """

    def __init__(self, max_size: int):
        self.max_size = max(0, int(max_size))
        self._d: "OrderedDict[bytes, np.ndarray]" = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, key: bytes) -> Optional[List[float]]:
        if self.max_size == 0:
            return None
        arr = self._d.get(key)
        if arr is None:
            self.misses += 1
            return None
        self._d.move_to_end(key)
        self.hits += 1
        return arr.tolist()

    def put(self, key: bytes, vec: Sequence[float]) -> None:
        if self.max_size == 0:
            return
        self._d[key] = np.asarray(vec, dtype=np.float32)
        self._d.move_to_end(key)
        while len(self._d) > self.max_size:
            self._d.popitem(last=False)
            self.evictions += 1

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "size": len(self._d),
                "max_size": self.max_size, "evictions": self.evictions}


def _call_kind(single: bool) -> str:
    """Which write-path stage is embedding: classified from the calling asyncio task.

    The provider's write drain embeds a turn (one text) then its noun labels (a
    batch); the extraction loop embeds claim texts. Diagnostic only.
    """
    try:
        task = asyncio.current_task()
        coro = task.get_coro() if task is not None else None
        name = getattr(coro, "__qualname__", "") or ""
    except RuntimeError:
        name = ""
    if "extraction_loop" in name:
        return "claim"
    if "awrite_drain" in name:
        return "turn" if single else "noun_label"
    return "other"


class CacheFirstEmbedder:
    """Drop-in for ``provider.embedder``: cache hit, else the live embedder."""

    def __init__(self, inner: Any, cache: EmbedCache, memo: Optional[LiveMemo] = None):
        self._inner = inner
        self._cache = cache
        self._memo = memo if memo is not None else LiveMemo(0)
        self.hits = 0
        self.misses = 0
        self.live_calls = 0
        self.live_by_kind: dict = {}
        self.live_failed = 0  # live embeds that returned None (e.g. a CUDA OOM)
        self.live_device = "not measured yet"

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def inner(self) -> Any:
        return self._inner

    async def embed_text(self, text: str, *, as_query: bool = False) -> Optional[List[float]]:
        if not text or not text.strip():
            return None
        out = await self._embed([text], as_query, single=True)
        return out[0] if out else None

    async def embed_texts(self, texts: Sequence[str], *, as_query: bool = False
                          ) -> List[Optional[List[float]]]:
        return await self._embed(texts, as_query, single=False)

    async def _embed(self, texts: Sequence[str], as_query: bool, *, single: bool
                     ) -> List[Optional[List[float]]]:
        out: List[Optional[List[float]]] = [None] * len(texts)
        miss_idx: List[int] = []
        miss_keys: dict = {}
        model_id = self._cache.model_id
        for i, text in enumerate(texts):
            if not text or not str(text).strip():
                continue
            payload = self._inner._nomic_prefix(str(text), as_query=as_query)
            key = cache_key(model_id, payload)
            vec = self._cache.get(key)
            if vec is not None:
                out[i] = vec
                self.hits += 1
                continue
            self.misses += 1
            vec = self._memo.get(key)
            if vec is not None:
                out[i] = vec
            else:
                miss_idx.append(i)
                miss_keys[i] = key
        if miss_idx:
            self.live_calls += 1
            kind = _call_kind(single)
            self.live_by_kind[kind] = self.live_by_kind.get(kind, 0) + len(miss_idx)
            fresh = await self._inner.embed_texts([texts[i] for i in miss_idx], as_query=as_query)
            for i, vec in zip(miss_idx, fresh):
                out[i] = vec
                if vec is None:
                    self.live_failed += 1
                else:
                    self._memo.put(miss_keys[i], vec)
        return out

    def stats(self) -> dict:
        return {
            "cache_sha256": self._cache.sha256,
            "cache_count": self._cache.count,
            "device": self._cache.manifest.get("device"),
            "precision": self._cache.manifest.get("precision"),
            "hits": self.hits,
            "misses": self.misses,
            "live_failed": self.live_failed,
            "live_calls": self.live_calls,
            "live_by_kind": dict(self.live_by_kind),
            "memo": self._memo.stats(),
            "live_embed_device": self.live_device,
            "live_providers": (getattr(self._inner, "providers_label", None)
                               or active_providers(self._inner) or "not measured yet"),
        }


def install_cache_embedder(provider: Any, cache: EmbedCache, *, memo_size: int = 0
                           ) -> CacheFirstEmbedder:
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
    wrapped = CacheFirstEmbedder(current, cache, LiveMemo(memo_size))
    providers = active_providers(current)
    if providers is not None:
        wrapped.live_device = "cpu" if not any("CUDA" in p for p in providers) else "cuda"
    provider.embedder = wrapped
    return wrapped


LIVE_EMBED_DEVICES = ("cpu", "auto", "server")
CPU_PROVIDERS = ["CPUExecutionProvider"]


def resolve_live_embed_device(requested: Optional[str], shards: int) -> str:
    """Device for cache-miss embeds. Shard processes never initialise CUDA.

    Misses are noun labels and claim texts produced during ingest. K shard processes
    each loading a CUDA model on one small GPU run it out of memory, embeds return None
    and claims keep a NULL fact_vec. A sharded run therefore embeds misses either on the
    CPU or through the single shared GPU server (``server``).
    """
    if requested not in (None, "cpu", "auto", "server"):
        raise SystemExit(f"refusing: live embed device must be CPU, auto or server, got "
                         f"{requested!r} (CUDA is only for the cache build and the server)")
    if shards > 1:
        if requested not in (None, "cpu", "server"):
            raise SystemExit("refusing: a sharded ingest must use CPU live embeds "
                             "(--live-embed-device cpu) or the shared server "
                             "(--live-embed-device server)")
        return requested or "cpu"
    return requested or "auto"


def apply_live_embed_env(device: str, environ: MutableMapping[str, str]) -> None:
    """Hide every GPU from this process. Must run before any model is built."""
    if device in ("cpu", "server"):
        environ["CUDA_VISIBLE_DEVICES"] = ""


def active_providers(embedder: Any) -> Optional[List[str]]:
    """ONNX execution providers of a loaded in-process model, or None if not loaded."""
    fe = getattr(embedder, "_fe", None)
    session = getattr(getattr(fe, "model", None), "model", None)
    getter = getattr(session, "get_providers", None)
    if not callable(getter):
        return None
    try:
        return [str(p) for p in getter()]
    except Exception:  # noqa: BLE001
        return None


def assert_no_cuda(embedder: Any) -> None:
    providers = active_providers(embedder)
    if providers and any("CUDA" in p or "Tensorrt" in p for p in providers):
        raise SystemExit(f"refusing: live embedder initialised a GPU provider: {providers}")


def force_cpu_embedder(embedder: Any) -> None:
    """Load the in-process model with only the CPU provider (no CUDA init).

    fastembed-gpu defaults to ``cuda=Device.AUTO``, i.e. CUDA whenever onnxruntime-gpu
    is installed, so the default Embedder path would load a GPU model.
    """
    if not getattr(embedder, "_local", False):
        raise SystemExit("refusing: CPU-forced live embeds need the in-process embedder")
    with embedder._load_lock:
        providers = active_providers(embedder)
        if providers is not None and not any("CUDA" in p or "Tensorrt" in p for p in providers):
            return
        from fastembed import TextEmbedding

        embedder._fe = TextEmbedding(
            model_name=resolve_local_model_id(embedder.model), providers=list(CPU_PROVIDERS)
        )


class LazyCpuEmbedder:
    """Opt-in fallback for the server client. Loads a CPU-only model on first use."""

    def __init__(self, model: str, dim: int):
        self._model, self._dim = model, dim
        self._emb: Optional[Embedder] = None

    async def embed_texts(self, texts: Sequence[str], *, as_query: bool = False
                          ) -> List[Optional[List[float]]]:
        if self._emb is None:
            emb = Embedder(url="", model=self._model, dim=self._dim)
            force_cpu_embedder(emb)
            self._emb = emb
        return await self._emb.embed_texts(texts, as_query=as_query)


def seed_shared_embedder(embedder: Any, model: str, dim: int) -> None:
    """Make provider.initialize() reuse this embedder (its warm-up included)."""
    _shared_embedder_cache[(resolve_local_model_id(model), "", dim)] = embedder


def prepare_live_embedder(url: Optional[str], model: str, dim: int, *, device: str,
                          server_url: Optional[str] = None, server_timeout_s: float = 5.0,
                          server_fallback: Optional[str] = None) -> Any:
    """Seed the process-wide shared embedder before provider.initialize() reuses it."""
    if device == "server":
        if not server_url:
            raise SystemExit("refusing: --live-embed-device server needs --embed-server URL")
        from scripts.lme_embed_client import EmbedServerUnavailable, ServerEmbedder, require_server

        fallback = LazyCpuEmbedder(model, dim) if server_fallback == "cpu" else None
        try:
            health = require_server(server_url, expected_model_id=resolve_local_model_id(model),
                                    expected_dim=dim, timeout_s=server_timeout_s)
        except EmbedServerUnavailable as exc:
            raise SystemExit(f"refusing: {exc}") from exc
        client = ServerEmbedder(server_url, model=model, dim=dim, fallback=fallback)
        client.providers_label = health.get("providers") or "not measured yet"
        seed_shared_embedder(client, model, dim)
        return client
    if device == "cpu" and not is_local_embed_url(url):
        raise SystemExit("refusing: CPU-forced live embeds need the in-process embedder")
    embedder = get_shared_embedder(url, model, dim)
    if device == "cpu":
        force_cpu_embedder(embedder)
        assert_no_cuda(embedder)
    return embedder


def cache_coverage(texts: Iterable[str], cache: "EmbedCache", embedder: Any) -> dict:
    """How many unique turn texts have a cached vector (claims/labels are never cached)."""
    seen: set = set()
    covered = 0
    for text in texts:
        if not text or not text.strip():
            continue
        key = cache_key(cache.model_id, embedder._nomic_prefix(text, as_query=False))
        if key in seen:
            continue
        seen.add(key)
        if cache.has(key):
            covered += 1
    total = len(seen)
    return {
        "unique_texts": total,
        "covered": covered,
        "missing": total - covered,
        "pct": round(100.0 * covered / total, 1) if total else 100.0,
    }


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
    ap.add_argument("--check", action="store_true",
                    help="preflight only: report turn-text coverage of an existing cache "
                         "(exit 1 below 100%%); embeds nothing")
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
    if args.check:
        cache = EmbedCache.load(out)
        cov = cache_coverage(texts, cache, Embedder(url="", model=args.model))
        print(json.dumps({**cov, "cache_sha256": cache.sha256, "device": cache.manifest.get("device")}))
        if cov["missing"]:
            print(f"WARNING: {cov['missing']} unique turn texts ({100 - cov['pct']:.1f}%) are not "
                  "cached; their embeds run live on the CPU in a sharded run. Rebuild the cache.")
            return 1
        return 0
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
