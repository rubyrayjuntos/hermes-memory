"""Shared embedding server (one CUDA model) and its shard-side client.

No test loads a model: the server takes an injected embed function, and the HTTP
tests bind 127.0.0.1 on an ephemeral port.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import threading
import time
import urllib.request

import pytest
from scripts.lme_embed_client import (
    EmbedServerUnavailable,
    ServerEmbedder,
    fetch_server_health,
    require_server,
)
from scripts.lme_embed_server import (
    EmbedHTTPServer,
    MicroBatcher,
    refuse_non_loopback,
)

from hermes_memory.embed import Embedder


def _vec(payload: str, dim: int = 768) -> list[float]:
    seed = hashlib.sha256(payload.encode()).digest()
    vals = [((seed[i % 32] + i * 3) % 251) / 251.0 - 0.5 for i in range(dim)]
    n = math.sqrt(sum(v * v for v in vals))
    return [v / n for v in vals]


class FakeModel:
    def __init__(self, fail_on=(), delay=0.0):
        self.calls: list[list[str]] = []
        self.fail_on = fail_on
        self.delay = delay
        self.lock = threading.Lock()

    def __call__(self, texts):
        with self.lock:
            self.calls.append(list(texts))
        if self.delay:
            time.sleep(self.delay)
        if any(f in t for f in self.fail_on for t in texts) and len(texts) > 1:
            raise RuntimeError("CUDA out of memory")
        out = []
        for t in texts:
            if any(f in t for f in self.fail_on):
                raise RuntimeError("CUDA out of memory")
            out.append(_vec(t))
        return out


@pytest.fixture
def served(request):
    model = FakeModel(fail_on=getattr(request, "param", ()))
    batcher = MicroBatcher(model, max_batch_texts=8, max_wait_ms=30, max_batch_chars=100000)
    batcher.start()
    server = EmbedHTTPServer(("127.0.0.1", 0), batcher, info={
        "model_id": "nomic-ai/nomic-embed-text-v1.5", "dim": 768, "device": "cuda",
        "providers": ["CUDAExecutionProvider"], "precision": "fp32"})
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    yield url, model, batcher
    server.shutdown()
    server.server_close()
    batcher.stop()


# -- batcher ------------------------------------------------------------------


def test_concurrent_requests_share_one_model_call_and_identical_payloads_are_deduped():
    model = FakeModel()
    b = MicroBatcher(model, max_batch_texts=64, max_wait_ms=150, max_batch_chars=10**6)
    b.start()
    results: dict[int, list] = {}

    def go(i, texts):
        results[i] = b.submit(texts)

    threads = [threading.Thread(target=go, args=(i, t)) for i, t in
               enumerate([["alpha", "shared"], ["beta", "shared"], ["gamma"]])]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    b.stop()
    assert len(model.calls) == 1
    assert sorted(model.calls[0]) == ["alpha", "beta", "gamma", "shared"]
    assert results[0][1] == results[1][1] == _vec("shared")
    assert results[2][0] == _vec("gamma")
    st = b.stats()
    assert st["requests"] == 3 and st["texts"] == 5 and st["unique_texts"] == 4
    assert st["model_calls"] == 1 and st["max_batch"] == 4


def test_padded_budget_splits_long_texts_into_small_calls():
    model = FakeModel()
    b = MicroBatcher(model, max_batch_texts=64, max_wait_ms=1, max_batch_chars=13000)
    b.start()
    texts = [f"s{i}" for i in range(10)] + ["y" * 6000 + str(i) for i in range(4)]
    out = b.submit(texts)
    b.stop()
    assert all(o is not None for o in out)
    for call in model.calls:
        assert len(call) == 1 or len(call) * max(len(t) for t in call) <= 13000
    assert sum(len(c) for c in model.calls) == len(texts)


def test_a_failing_batch_is_halved_so_only_the_bad_text_is_null():
    model = FakeModel(fail_on=("BAD",))
    b = MicroBatcher(model, max_batch_texts=64, max_wait_ms=1, max_batch_chars=10**6)
    b.start()
    out = b.submit(["ok one", "BAD text", "ok two", "ok three"])
    b.stop()
    assert out[1] is None
    assert out[0] == _vec("ok one") and out[2] == _vec("ok two") and out[3] == _vec("ok three")
    assert b.stats()["failed_texts"] == 1


def test_stats_have_latency_and_batch_size_histogram():
    b = MicroBatcher(FakeModel(), max_batch_texts=4, max_wait_ms=1, max_batch_chars=10**6)
    b.start()
    for _ in range(3):
        b.submit(["a", "b"])
    b.stop()
    st = b.stats()
    assert st["model_calls"] >= 1 and st["model_seconds"] >= 0
    assert st["batch_size_hist"]
    assert set(st) >= {"requests", "texts", "unique_texts", "model_calls", "max_batch",
                       "failed_texts", "model_seconds", "batch_size_hist"}
    json.dumps(st)


# -- HTTP server and client -----------------------------------------------------


def test_server_binds_loopback_only():
    refuse_non_loopback("127.0.0.1")
    refuse_non_loopback("localhost")
    for host in ("0.0.0.0", "192.168.1.5", ""):
        with pytest.raises(SystemExit, match="loopback"):
            refuse_non_loopback(host)


def test_health_reports_model_device_and_providers(served):
    url, _, _ = served
    h = fetch_server_health(url, timeout_s=5)
    assert h["model_id"] == "nomic-ai/nomic-embed-text-v1.5" and h["dim"] == 768
    assert h["device"] == "cuda" and h["precision"] == "fp32"


def test_client_vectors_match_the_direct_embedder_and_payloads_carry_the_prefix(served):
    url, model, _ = served
    client = ServerEmbedder(url, model="nomic-embed-text", dim=768)
    out = asyncio.run(client.embed_texts(["hello world", "", "second"]))
    assert out[1] is None
    assert out[0] == pytest.approx(_vec("search_document: hello world"), abs=1e-6)
    assert out[2] == pytest.approx(_vec("search_document: second"), abs=1e-6)
    q = asyncio.run(client.embed_text("hello world", as_query=True))
    assert q == pytest.approx(_vec("search_query: hello world"), abs=1e-6)
    assert isinstance(client, Embedder) and client._local is True
    assert client.client_stats()["errors"] == 0


def test_client_records_latency_and_batch_sizes(served):
    url, _, _ = served
    client = ServerEmbedder(url, model="nomic-embed-text", dim=768)
    asyncio.run(client.embed_texts(["a", "b", "c"]))
    asyncio.run(client.embed_text("d"))
    s = client.client_stats()
    assert s["requests"] == 2 and s["texts"] == 4 and s["errors"] == 0
    assert s["batch_texts"]["max"] == 3 and s["batch_texts"]["mean"] == pytest.approx(2.0)
    assert s["latency_ms"]["p50"] >= 0 and s["latency_ms"]["max"] >= s["latency_ms"]["p50"]
    assert s["url"] == url
    json.dumps(s)


def test_server_side_stats_are_fetchable(served):
    url, _, _ = served
    ServerEmbedder(url, model="nomic-embed-text", dim=768)
    asyncio.run(ServerEmbedder(url, model="nomic-embed-text", dim=768).embed_texts(["x"]))
    with urllib.request.urlopen(url + "/stats", timeout=5) as r:
        stats = json.load(r)
    assert stats["requests"] >= 1


def test_oversized_and_malformed_requests_are_rejected(served):
    url, _, _ = served
    for body in (b"not json", json.dumps({"payloads": "x"}).encode(),
                 json.dumps({"payloads": ["x"] * 5000}).encode()):
        req = urllib.request.Request(url + "/embed", data=body,
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(req, timeout=5)
        assert info.value.code == 400


def _dead_url():
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


def test_unreachable_server_fails_closed_with_a_reason_code_at_preflight():
    with pytest.raises(EmbedServerUnavailable) as info:
        require_server(_dead_url(), expected_model_id="nomic-ai/nomic-embed-text-v1.5",
                       expected_dim=768, timeout_s=0.5)
    assert info.value.reason == "embed_server_unreachable"
    assert "embed_server_unreachable" in str(info.value)


def test_preflight_refuses_a_server_with_another_model_or_dim(served):
    url, _, _ = served
    with pytest.raises(EmbedServerUnavailable) as info:
        require_server(url, expected_model_id="other-model", expected_dim=768, timeout_s=5)
    assert info.value.reason == "embed_server_mismatch"
    with pytest.raises(EmbedServerUnavailable):
        require_server(url, expected_model_id="nomic-ai/nomic-embed-text-v1.5",
                       expected_dim=384, timeout_s=5)
    health = require_server(url, expected_model_id="nomic-ai/nomic-embed-text-v1.5",
                            expected_dim=768, timeout_s=5)
    assert health["device"] == "cuda"


def test_non_loopback_server_url_is_refused():
    with pytest.raises(SystemExit, match="loopback"):
        ServerEmbedder("http://192.168.1.9:8791", model="nomic-embed-text", dim=768)
    with pytest.raises(SystemExit, match="http"):
        ServerEmbedder("ftp://127.0.0.1:1", model="nomic-embed-text", dim=768)


def test_mid_run_failure_returns_none_and_counts_errors_never_a_silent_fallback():
    client = ServerEmbedder(_dead_url(), model="nomic-embed-text", dim=768, timeout_s=0.5,
                            retries=0)
    out = asyncio.run(client.embed_texts(["one", "two"]))
    assert out == [None, None]
    s = client.client_stats()
    assert s["errors"] == 1 and s["failed_texts"] == 2 and s["fallback_embeds"] == 0
    assert s["unrecovered_errors"] == 1
    assert s["last_error_reason"] == "embed_server_error"


def test_opt_in_cpu_fallback_is_used_only_when_given_and_is_counted():
    class CpuFallback:
        def __init__(self):
            self.seen: list[list[str]] = []

        async def embed_texts(self, texts, *, as_query=False):
            self.seen.append(list(texts))
            return [[0.25] * 768 for _ in texts]

    fb = CpuFallback()
    client = ServerEmbedder(_dead_url(), model="nomic-embed-text", dim=768, timeout_s=0.5,
                            retries=0, fallback=fb)
    out = asyncio.run(client.embed_texts(["one", "two"]))
    assert out == [[0.25] * 768, [0.25] * 768]
    assert fb.seen == [["one", "two"]]
    s = client.client_stats()
    assert s["fallback_embeds"] == 2 and s["errors"] == 1 and s["fallback"] == "cpu"
    assert s["unrecovered_errors"] == 0
    plain = ServerEmbedder(_dead_url(), model="nomic-embed-text", dim=768, timeout_s=0.5, retries=0)
    assert plain.client_stats()["fallback"] == "off"


def test_concurrent_shards_are_batched_together_by_the_server(served):
    url, model, batcher = served
    clients = [ServerEmbedder(url, model="nomic-embed-text", dim=768) for _ in range(4)]

    def go(c, i):
        asyncio.run(c.embed_texts([f"shard{i} label {j}" for j in range(3)]))

    ts = [threading.Thread(target=go, args=(c, i)) for i, c in enumerate(clients)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert batcher.stats()["texts"] == 12
    assert batcher.stats()["model_calls"] < 4 or batcher.stats()["max_batch"] > 3


@pytest.mark.parametrize("served", [("BADTEXT",)], indirect=True)
def test_null_vector_in_a_200_response_counts_as_an_unrecovered_failure(served):
    url, _, _ = served
    client = ServerEmbedder(url, model="nomic-embed-text", dim=768, retries=0)
    out = asyncio.run(client.embed_texts(["fine one", "BADTEXT here", "fine two"]))
    assert out[0] is not None and out[2] is not None and out[1] is None
    s = client.client_stats()
    assert s["errors"] == 1 and s["failed_texts"] == 1 and s["unrecovered_errors"] == 1
    assert s["last_error_reason"] == "embed_server_error"


@pytest.mark.parametrize("served", [("BADTEXT",)], indirect=True)
def test_null_vector_goes_to_the_opt_in_fallback_only_for_the_failed_text(served):
    url, _, _ = served

    class CpuFallback:
        def __init__(self):
            self.seen: list[list[str]] = []

        async def embed_texts(self, texts, *, as_query=False):
            self.seen.append(list(texts))
            return [[0.5] * 768 for _ in texts]

    fb = CpuFallback()
    client = ServerEmbedder(url, model="nomic-embed-text", dim=768, retries=0, fallback=fb)
    out = asyncio.run(client.embed_texts(["fine one", "BADTEXT here"]))
    assert out[1] == [0.5] * 768
    assert out[0] == pytest.approx(_vec("search_document: fine one"), abs=1e-6)
    assert fb.seen == [["BADTEXT here"]]
    s = client.client_stats()
    assert s["fallback_embeds"] == 1 and s["unrecovered_errors"] == 0 and s["errors"] == 1
