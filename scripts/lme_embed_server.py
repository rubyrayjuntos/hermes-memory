"""One shared embedding server for sharded LongMemEval ingest (loopback only).

Why: a sharded ingest cannot give every shard its own CUDA model on a 4 GB card
(ORT out-of-memory returns no vectors), and CPU-only live embeds made arm C2 CPU-bound
(RUNBOOK §P). Noun labels and claim texts only exist during ingest, so they cannot be
cached. This process holds ONE fastembed model on the GPU; shards keep CUDA hidden and
send their live embeds here over HTTP on 127.0.0.1.

Requests from all shards are micro-batched: the worker waits up to ``--max-wait-ms``
after the first request, merges what arrived, drops duplicate payloads, sorts by
length and calls the model in chunks whose padded size (count x longest text) stays
under ``--max-batch-chars``. A failing chunk is halved until only the bad text is null.

The server embeds the exact payload it is sent (the client has already applied the
``search_document:`` prefix), so it does not need to know about prefixes. It stores no
text and logs none. There is no authentication: it binds to loopback only.

Usage::

    python scripts/lme_embed_server.py --device cuda --port 8791   # needs fastembed-gpu
    curl -s http://127.0.0.1:8791/health
"""
from __future__ import annotations

import argparse
import base64
import json
import queue
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.lme_embed_cache import _padded_batches  # noqa: E402

EmbedFn = Callable[[List[str]], List[Optional[List[float]]]]
DEFAULT_PORT = 8791
MAX_BODY_BYTES = 32 * 1024 * 1024
MAX_PAYLOADS_PER_REQUEST = 1024
MAX_PAYLOAD_CHARS = 16000
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def refuse_non_loopback(host: str) -> None:
    if host not in _LOOPBACK:
        raise SystemExit(f"refusing: the embed server binds loopback only (got {host!r})")


class _Job:
    __slots__ = ("payloads", "result", "event", "enqueued")

    def __init__(self, payloads: List[str]):
        self.payloads = payloads
        self.result: List[Optional[List[float]]] = [None] * len(payloads)
        self.event = threading.Event()
        self.enqueued = time.monotonic()


class MicroBatcher:
    """Merge concurrent requests into few model calls."""

    def __init__(self, embed_fn: EmbedFn, *, max_batch_texts: int = 32, max_wait_ms: float = 5.0,
                 max_batch_chars: int = 24000):
        self._embed = embed_fn
        self._max_texts = max(1, int(max_batch_texts))
        self._wait_s = max(0.0, float(max_wait_ms)) / 1000.0
        self._max_chars = int(max_batch_chars)
        self._q: "queue.Queue[Optional[_Job]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._s = {"requests": 0, "texts": 0, "unique_texts": 0, "model_calls": 0,
                   "max_batch": 0, "failed_texts": 0, "model_seconds": 0.0, "merged_rounds": 0}
        self._hist: Dict[int, int] = {}

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="lme-embed-batcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._q.put(None)
        if self._thread is not None:
            self._thread.join(timeout=10)

    def submit(self, payloads: Sequence[str], timeout_s: float = 600.0) -> List[Optional[List[float]]]:
        job = _Job(list(payloads))
        if not job.payloads:
            return []
        self._q.put(job)
        if not job.event.wait(timeout_s):
            raise TimeoutError("embed batch timed out")
        return job.result

    def stats(self) -> dict:
        with self._lock:
            out = dict(self._s)
            out["model_seconds"] = round(out["model_seconds"], 3)
            out["batch_size_hist"] = {str(k): v for k, v in sorted(self._hist.items())}
        return out

    def _loop(self) -> None:
        while True:
            first = self._q.get()
            if first is None:
                return
            jobs = [first]
            total = len(first.payloads)
            deadline = time.monotonic() + self._wait_s
            while total < self._max_texts:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    nxt = self._q.get(timeout=remaining)
                except queue.Empty:
                    break
                if nxt is None:
                    self._q.put(None)
                    break
                jobs.append(nxt)
                total += len(nxt.payloads)
            try:
                self._run(jobs)
            finally:
                for job in jobs:
                    job.event.set()

    def _run(self, jobs: List[_Job]) -> None:
        unique: Dict[str, int] = {}
        order: List[str] = []
        n_texts = 0
        for job in jobs:
            for text in job.payloads:
                n_texts += 1
                if text not in unique:
                    unique[text] = len(order)
                    order.append(text)
        vectors: Dict[str, Optional[List[float]]] = {}
        items = sorted(((i, t) for t, i in unique.items()), key=lambda it: len(it[1]))
        with self._lock:
            self._s["requests"] += len(jobs)
            self._s["texts"] += n_texts
            self._s["unique_texts"] += len(order)
            if len(jobs) > 1:
                self._s["merged_rounds"] += 1
        for chunk in _padded_batches(items, self._max_texts, self._max_chars):
            self._embed_chunk([t for _, t in chunk], vectors)
        for job in jobs:
            job.result = [vectors.get(t) for t in job.payloads]

    def _embed_chunk(self, texts: List[str], out: Dict[str, Optional[List[float]]]) -> None:
        t0 = time.monotonic()
        try:
            vecs = self._embed(list(texts))
            if len(vecs) != len(texts):
                raise ValueError("model returned the wrong number of vectors")
        except Exception:  # noqa: BLE001 - halve so only the bad text is lost
            if len(texts) == 1:
                out[texts[0]] = None
                with self._lock:
                    self._s["failed_texts"] += 1
                return
            mid = len(texts) // 2
            self._embed_chunk(texts[:mid], out)
            self._embed_chunk(texts[mid:], out)
            return
        dt = time.monotonic() - t0
        with self._lock:
            self._s["model_calls"] += 1
            self._s["model_seconds"] += dt
            self._s["max_batch"] = max(self._s["max_batch"], len(texts))
            self._hist[len(texts)] = self._hist.get(len(texts), 0) + 1
        for text, vec in zip(texts, vecs):
            out[text] = vec


def encode_vector(vec: Optional[Sequence[float]]) -> Optional[str]:
    if vec is None:
        return None
    return base64.b64encode(np.asarray(vec, dtype=np.float32).tobytes()).decode("ascii")


class _Handler(BaseHTTPRequestHandler):
    server: "EmbedHTTPServer"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # never log request data
        return

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send(200, {**self.server.info, "status": "ok"})
        elif self.path == "/stats":
            self._send(200, self.server.batcher.stats())
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/embed":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("bad content length")
            body = json.loads(self.rfile.read(length))
            payloads = body["payloads"]
            if (not isinstance(payloads, list) or len(payloads) > MAX_PAYLOADS_PER_REQUEST
                    or not all(isinstance(p, str) and 0 < len(p) <= MAX_PAYLOAD_CHARS
                               for p in payloads)):
                raise ValueError("bad payloads")
        except Exception:  # noqa: BLE001
            self._send(400, {"error": "bad request"})
            return
        try:
            vecs = self.server.batcher.submit(payloads)
        except Exception:  # noqa: BLE001
            self._send(503, {"error": "embed failed"})
            return
        self._send(200, {"dim": self.server.info.get("dim"),
                         "vectors": [encode_vector(v) for v in vecs]})


class EmbedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple, batcher: MicroBatcher, *, info: dict):
        refuse_non_loopback(addr[0])
        super().__init__(addr, _Handler)
        self.batcher = batcher
        self.info = dict(info)


def build_model_fn(device: str, model: str):
    """(embed_fn, info) for the real in-process model. CUDA never falls back to CPU."""
    from scripts.lme_embed_cache import _cuda_embedder, active_providers

    from hermes_memory.embed import Embedder, resolve_local_model_id

    if device == "cuda":
        emb = _cuda_embedder(model)
    else:
        emb = Embedder(url="", model=model)
    emb._embed_local_sync(["search_document: warmup"])
    providers = active_providers(emb) or []
    if device == "cuda" and not any("CUDA" in p for p in providers):
        raise SystemExit(f"refusing: the model did not load on CUDA (providers {providers})")
    info = {"model_id": resolve_local_model_id(emb.model), "dim": int(emb.dim), "device": device,
            "providers": providers, "precision": "fp32"}
    return emb._embed_local_sync, info


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    ap.add_argument("--model", default="nomic-embed-text")
    ap.add_argument("--max-batch-texts", type=int, default=32)
    ap.add_argument("--max-wait-ms", type=float, default=5.0)
    ap.add_argument("--max-batch-chars", type=int, default=24000,
                    help="cap on batch count x longest payload (bounds GPU attention memory)")
    args = ap.parse_args(argv)
    refuse_non_loopback(args.host)
    embed_fn, info = build_model_fn(args.device, args.model)
    batcher = MicroBatcher(embed_fn, max_batch_texts=args.max_batch_texts,
                           max_wait_ms=args.max_wait_ms, max_batch_chars=args.max_batch_chars)
    batcher.start()
    server = EmbedHTTPServer((args.host, args.port), batcher, info=info)

    def _stop(*_a: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    url = f"http://{args.host}:{server.server_address[1]}"
    print(json.dumps({"ready": True, "url": url, **info}), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        batcher.stop()
        print(json.dumps({"final_stats": batcher.stats()}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
