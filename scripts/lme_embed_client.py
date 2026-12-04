"""Shard-side client for scripts/lme_embed_server.py (loopback HTTP, stdlib only).

``ServerEmbedder`` is an ``Embedder`` whose ``embed_texts`` sends the already-prefixed
payloads to the shared GPU server. It keeps the ``Embedder`` contract (one vector or
None per input), so the cache-first wrapper, the provider write path and the extraction
worker use it unchanged. Failures are never silent: they are counted, returned as None,
and the ingest fails the question closed with ``embed_server_error``. A CPU fallback
exists only when a fallback embedder is passed in (``--embed-server-fallback cpu``).
"""
from __future__ import annotations

import asyncio
import base64
import json
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, List, Optional, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from hermes_memory.embed import Embedder  # noqa: E402

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_MAX_SAMPLES = 200_000


class EmbedServerUnavailable(RuntimeError):
    """``reason`` is ``embed_server_unreachable`` or ``embed_server_mismatch``."""

    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        super().__init__(f"{reason}: {detail}" if detail else reason)


def check_server_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url or "")
    if parsed.scheme != "http":
        raise SystemExit("refusing: --embed-server must be an http:// URL on loopback")
    if (parsed.hostname or "") not in _LOOPBACK:
        raise SystemExit("refusing: --embed-server must be on loopback (127.0.0.1)")
    return url.rstrip("/")


def _get_json(url: str, timeout_s: float) -> dict:
    with urllib.request.urlopen(url, timeout=timeout_s) as resp:  # noqa: S310 - loopback checked
        return json.load(resp)


def fetch_server_health(url: str, *, timeout_s: float = 5.0) -> dict:
    return _get_json(check_server_url(url) + "/health", timeout_s)


def require_server(url: str, *, expected_model_id: str, expected_dim: int,
                   timeout_s: float = 5.0) -> dict:
    """Preflight: the server answers and serves the model the cache was built with."""
    try:
        health = fetch_server_health(url, timeout_s=timeout_s)
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        raise EmbedServerUnavailable("embed_server_unreachable",
                                     f"{url} ({type(exc).__name__})") from exc
    if health.get("model_id") != expected_model_id or int(health.get("dim") or 0) != expected_dim:
        raise EmbedServerUnavailable(
            "embed_server_mismatch",
            f"server serves {health.get('model_id')!r} dim {health.get('dim')}, "
            f"expected {expected_model_id!r} dim {expected_dim}")
    return health


def _summary(values: List[float], *, ints: bool = False) -> dict:
    if not values:
        return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0}
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
    cast = (lambda v: int(v)) if ints else (lambda v: round(float(v), 3))
    return {"mean": round(statistics.fmean(values), 3), "p50": cast(statistics.median(values)),
            "p95": cast(p95), "max": cast(ordered[-1])}


class ServerEmbedder(Embedder):
    """Drop-in live embedder that talks to the shared GPU server."""

    def __init__(self, url: str, model: str = "nomic-embed-text", dim: int = 768, *,
                 timeout_s: float = 120.0, retries: int = 1, fallback: Any = None):
        super().__init__(url="", model=model, dim=dim)  # local contract: prefix + dim
        self.server_url = check_server_url(url)
        self._timeout = float(timeout_s)
        self._retries = max(0, int(retries))
        self._fallback = fallback
        self._lock = threading.Lock()
        self._latency_ms: List[float] = []
        self._batch_texts: List[float] = []
        self._requests = 0
        self._texts = 0
        self._errors = 0
        self._unrecovered = 0
        self._failed_texts = 0
        self._fallback_embeds = 0
        self._last_error_reason: Optional[str] = None
        self.providers_label: Any = "not measured yet"

    # -- transport --------------------------------------------------------------

    def _post(self, payloads: List[str]) -> List[Optional[List[float]]]:
        body = json.dumps({"payloads": payloads}).encode("utf-8")
        req = urllib.request.Request(self.server_url + "/embed", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
            data = json.load(resp)
        out: List[Optional[List[float]]] = []
        for item in data["vectors"]:
            if item is None:
                out.append(None)
                continue
            arr = np.frombuffer(base64.b64decode(item), dtype=np.float32)
            out.append(arr.tolist() if arr.shape[0] == self.dim else None)
        if len(out) != len(payloads):
            raise ValueError("server returned the wrong number of vectors")
        return out

    def _send(self, payloads: List[str]) -> List[Optional[List[float]]]:
        last: Optional[BaseException] = None
        for attempt in range(self._retries + 1):
            t0 = time.perf_counter()
            try:
                out = self._post(payloads)
            except (urllib.error.URLError, OSError, ValueError, KeyError, TimeoutError) as exc:
                last = exc
                if attempt < self._retries:
                    time.sleep(0.2 * (attempt + 1))
                continue
            dt = (time.perf_counter() - t0) * 1000.0
            with self._lock:
                self._requests += 1
                self._texts += len(payloads)
                if len(self._latency_ms) < _MAX_SAMPLES:
                    self._latency_ms.append(dt)
                    self._batch_texts.append(len(payloads))
            return out
        with self._lock:
            self._errors += 1
            self._failed_texts += len(payloads)
            self._last_error_reason = "embed_server_error"
        raise _ServerRequestFailed(type(last).__name__ if last else "unknown")

    # -- Embedder contract --------------------------------------------------------

    async def embed_texts(self, texts: Sequence[str], *, as_query: bool = False
                          ) -> List[Optional[List[float]]]:
        if not texts:
            return []
        out: List[Optional[List[float]]] = [None] * len(texts)
        idx: List[int] = []
        payloads: List[str] = []
        for i, text in enumerate(texts):
            if text and str(text).strip():
                idx.append(i)
                payloads.append(self._nomic_prefix(str(text), as_query=as_query))
        if not payloads:
            return out
        try:
            vecs = await asyncio.to_thread(self._send, payloads)
        except _ServerRequestFailed:
            vecs = [None] * len(idx)  # the request was already counted in _send
        else:
            # a null in a successful response is a text the server could not embed
            bad = sum(1 for v in vecs if v is None)
            if bad:
                with self._lock:
                    self._errors += 1
                    self._failed_texts += bad
                    self._last_error_reason = "embed_server_error"
        missing = [k for k, v in enumerate(vecs) if v is None]
        if missing:
            if self._fallback is None:
                with self._lock:
                    self._unrecovered += 1
            else:
                fresh = await self._fallback.embed_texts(
                    [texts[idx[k]] for k in missing], as_query=as_query)
                vecs = list(vecs)
                for k, v in zip(missing, fresh):
                    vecs[k] = v
                with self._lock:
                    self._fallback_embeds += len(missing)
                    if any(v is None for v in fresh):
                        self._unrecovered += 1
        for i, vec in zip(idx, vecs):
            out[i] = vec
        return out

    # -- diagnostics ----------------------------------------------------------------

    def client_stats(self) -> dict:
        with self._lock:
            return {
                "url": self.server_url,
                "requests": self._requests,
                "texts": self._texts,
                "errors": self._errors,
                "unrecovered_errors": self._unrecovered,
                "failed_texts": self._failed_texts,
                "fallback_embeds": self._fallback_embeds,
                "fallback": "cpu" if self._fallback is not None else "off",
                "last_error_reason": self._last_error_reason,
                "latency_ms": _summary(list(self._latency_ms)),
                "batch_texts": _summary(list(self._batch_texts), ints=True),
            }

    def fetch_server_stats(self) -> Any:
        try:
            return _get_json(self.server_url + "/stats", 5.0)
        except Exception:  # noqa: BLE001
            return "not measured yet"


class _ServerRequestFailed(RuntimeError):
    pass
