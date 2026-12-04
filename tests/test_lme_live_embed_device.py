"""Live (cache-miss) embeds are CPU-only in shard mode; CUDA is never requested.

Cache misses are noun labels and extracted-claim texts. They are produced during
ingest, so they cannot be precached. In a sharded run every shard must embed them
on the CPU, or each process loads its own CUDA model on a 4 GB card.
No test here loads a model: fastembed is replaced by a recorder.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest
from scripts import lme_embed_cache as cache_mod
from scripts.lme_embed_cache import (
    CacheFirstEmbedder,
    EmbedCache,
    apply_live_embed_env,
    assert_no_cuda,
    build_cache,
    cache_coverage,
    force_cpu_embedder,
    prepare_live_embedder,
    resolve_live_embed_device,
)

from hermes_memory.embed import Embedder, get_shared_embedder

SCRIPTS = Path(__file__).resolve().parents[1] / "docs/evals/longmemeval/500_run/scripts"


class _FakeSession:
    def __init__(self, providers):
        self._p = providers

    def get_providers(self):
        return list(self._p)


class _FakeTextEmbedding:
    calls: list[dict] = []

    def __init__(self, model_name, **kwargs):
        type(self).calls.append({"model_name": model_name, **kwargs})
        providers = kwargs.get("providers") or ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.model = types.SimpleNamespace(model=_FakeSession(providers))

    def embed(self, texts, **kw):
        for _ in texts:
            yield [0.1] * 768


@pytest.fixture
def fake_fastembed(monkeypatch):
    _FakeTextEmbedding.calls = []
    mod = types.ModuleType("fastembed")
    mod.TextEmbedding = _FakeTextEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    get_shared_embedder.cache_clear()
    yield _FakeTextEmbedding
    get_shared_embedder.cache_clear()


def test_default_device_is_cpu_when_sharded_and_auto_for_one_process():
    assert resolve_live_embed_device(None, shards=4) == "cpu"
    assert resolve_live_embed_device(None, shards=1) == "auto"
    assert resolve_live_embed_device("cpu", shards=1) == "cpu"
    assert resolve_live_embed_device("auto", shards=1) == "auto"


@pytest.mark.parametrize("requested", ["auto", "cuda"])
def test_sharded_run_refuses_any_non_cpu_live_device(requested):
    with pytest.raises(SystemExit, match="CPU"):
        resolve_live_embed_device(requested, shards=2)


def test_cpu_device_hides_cuda_from_the_process_environment():
    env = {"CUDA_VISIBLE_DEVICES": "0", "PATH": "/usr/bin"}
    apply_live_embed_env("cpu", env)
    assert env["CUDA_VISIBLE_DEVICES"] == ""
    assert env["PATH"] == "/usr/bin"
    env = {"CUDA_VISIBLE_DEVICES": "0"}
    apply_live_embed_env("auto", env)
    assert env["CUDA_VISIBLE_DEVICES"] == "0"


def test_force_cpu_embedder_requests_only_the_cpu_provider(fake_fastembed):
    emb = Embedder(url="", model="nomic-embed-text")
    force_cpu_embedder(emb)
    (call,) = fake_fastembed.calls
    assert call["providers"] == ["CPUExecutionProvider"]
    assert not call.get("cuda")
    assert call["model_name"] == "nomic-ai/nomic-embed-text-v1.5"
    assert_no_cuda(emb)  # does not raise
    # Idempotent: a loaded CPU model is not rebuilt.
    force_cpu_embedder(emb)
    assert len(fake_fastembed.calls) == 1


def test_assert_no_cuda_catches_a_cuda_session(fake_fastembed):
    emb = Embedder(url="", model="nomic-embed-text")
    emb._fe = fake_fastembed("m")  # default fake providers include CUDA
    with pytest.raises(SystemExit, match="CUDA"):
        assert_no_cuda(emb)
    # An embedder that has not loaded yet has nothing to check.
    assert_no_cuda(Embedder(url="", model="nomic-embed-text"))


def test_force_cpu_replaces_an_already_loaded_cuda_model(fake_fastembed):
    emb = Embedder(url="", model="nomic-embed-text")
    emb._fe = fake_fastembed("m")
    force_cpu_embedder(emb)
    assert fake_fastembed.calls[-1]["providers"] == ["CPUExecutionProvider"]
    assert_no_cuda(emb)


def test_prepare_live_embedder_seeds_the_shared_embedder_the_provider_will_reuse(fake_fastembed):
    emb = prepare_live_embedder("", "nomic-embed-text", 768, device="cpu")
    # provider.initialize() asks get_shared_embedder for the same object, so the
    # warm-up it schedules finds a CPU model instead of building a default one.
    assert get_shared_embedder("", "nomic-embed-text", 768) is emb
    assert [c["providers"] for c in fake_fastembed.calls] == [["CPUExecutionProvider"]]
    assert_no_cuda(emb)


def test_prepare_live_embedder_leaves_auto_alone(fake_fastembed):
    emb = prepare_live_embedder("", "nomic-embed-text", 768, device="auto")
    assert fake_fastembed.calls == []
    assert emb._fe is None


def test_prepare_refuses_a_remote_embedder_in_cpu_mode(fake_fastembed):
    with pytest.raises(SystemExit, match="in-process"):
        prepare_live_embedder("http://127.0.0.1:11434/v1", "nomic-embed-text", 768, device="cpu")


def test_cuda_embedder_is_only_built_by_the_cache_builder_flag(monkeypatch):
    called = []
    monkeypatch.setattr(cache_mod, "_cuda_embedder", lambda model: called.append(model))
    # Building an in-process live embedder for ingest never goes through it.
    prepare_live_embedder("", "nomic-embed-text", 768, device="auto")
    assert called == []


def _fake_inner(failed_for=()):
    emb = Embedder(url="", model="nomic-embed-text")

    def _sync(texts):
        return [None if any(f in t for f in failed_for) else [0.5] * 768 for t in texts]

    emb._embed_local_sync = _sync  # type: ignore[method-assign]
    return emb


def test_live_failures_are_counted_so_unembedded_claims_are_diagnosable(tmp_path):
    build_cache(["cached turn"], _fake_inner(), tmp_path / "c")
    wrapped = CacheFirstEmbedder(_fake_inner(failed_for=("boom",)), EmbedCache.load(tmp_path / "c"))
    wrapped.live_device = "cpu"
    out = asyncio.run(wrapped.embed_texts(["cached turn", "fine claim", "boom claim"]))
    assert out[0] is not None and out[1] is not None and out[2] is None
    stats = wrapped.stats()
    assert stats["hits"] == 1 and stats["misses"] == 2
    assert stats["live_failed"] == 1
    assert stats["live_embed_device"] == "cpu"


def test_coverage_counts_turn_texts_missing_from_the_cache(tmp_path):
    texts = ["alpha turn text", "beta turn text", "gamma turn text"]
    build_cache(texts[:2], _fake_inner(), tmp_path / "c")
    cache = EmbedCache.load(tmp_path / "c")
    inner = Embedder(url="", model="nomic-embed-text")
    cov = cache_coverage(texts + texts[:1], cache, inner)
    assert cov == {"unique_texts": 3, "covered": 2, "missing": 1, "pct": pytest.approx(66.7, abs=0.1)}
    assert cache_coverage(texts[:2], cache, inner)["pct"] == 100.0


def _load_ingest(monkeypatch, tmp_path, argv):
    monkeypatch.setenv("LME_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    monkeypatch.setattr(sys, "argv", ["lme_full_ingest.py", *argv])
    sys.modules.pop("lme_paths", None)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("lme_ingest_device_under_test",
                                                  SCRIPTS / "lme_full_ingest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ingest_script_hides_cuda_before_any_model_import_in_shard_mode(monkeypatch, tmp_path):
    _load_ingest(monkeypatch, tmp_path, ["--shards", "4", "--shard-index", "1"])
    assert os.environ["CUDA_VISIBLE_DEVICES"] == ""


def test_ingest_script_leaves_cuda_alone_for_a_single_auto_process(monkeypatch, tmp_path):
    _load_ingest(monkeypatch, tmp_path, [])
    assert os.environ["CUDA_VISIBLE_DEVICES"] == "0"


def test_ingest_flag_and_validation(monkeypatch, tmp_path):
    ingest = _load_ingest(monkeypatch, tmp_path, [])
    args = ingest.parse_args(["--shards", "4", "--shard-index", "0", "--embed-cache", "x"])
    assert args.live_embed_device is None
    assert ingest.effective_live_device(args) == "cpu"
    assert ingest.effective_live_device(ingest.parse_args([])) == "auto"
    with pytest.raises(SystemExit):
        ingest.parse_args(["--live-embed-device", "cuda"])
    bad = ingest.parse_args(["--shards", "2", "--shard-index", "0", "--live-embed-device", "auto",
                             "--embed-cache", "x"])
    with pytest.raises(SystemExit, match="CPU"):
        ingest.validate_args(bad)
    nocache = ingest.parse_args(["--shards", "2", "--shard-index", "0"])
    with pytest.raises(SystemExit, match="--embed-cache"):
        ingest.validate_args(nocache)
    ingest.validate_args(ingest.parse_args([]))


def test_build_provider_forces_cpu_before_the_provider_exists(monkeypatch, tmp_path, fake_fastembed):
    ingest = _load_ingest(monkeypatch, tmp_path, ["--shards", "2", "--shard-index", "0"])
    order: list[str] = []

    class FakeProvider:
        def __init__(self, config):
            order.append("provider")
            self.config = config

    monkeypatch.setattr(ingest, "HybridAgeMemoryProvider", FakeProvider)
    real_prepare = ingest.prepare_live_embedder

    def spy(*a, **k):
        order.append("prepare")
        return real_prepare(*a, **k)

    monkeypatch.setattr(ingest, "prepare_live_embedder", spy)
    cfg = types.SimpleNamespace(embed_url="", embed_model="nomic-embed-text", embed_dim=768)
    args = ingest.parse_args(["--shards", "2", "--shard-index", "0", "--embed-cache", "x"])
    provider = ingest.build_provider(cfg, args)
    assert order == ["prepare", "provider"]
    assert provider.config is cfg
    assert all(c["providers"] == ["CPUExecutionProvider"] for c in fake_fastembed.calls)


def test_runbook_arm_c_builds_the_cache_on_gpu_then_shards_on_cpu():
    book = (SCRIPTS.parent / "RUNBOOK.md").read_text()
    arm_c = book[book.index("Arm C"):]
    assert arm_c.index("--device cuda") < arm_c.index("--shards 4")
    assert "--live-embed-device cpu" in book
    assert "8/8" in book
    json.dumps({})


def test_runbook_builds_the_profile_cache_before_the_first_arm_that_reads_it():
    book = (SCRIPTS.parent / "RUNBOOK.md").read_text()
    section = book[book.index("## P. 8-question profiling run"):book.index("## 4. Ingest")]
    assert section.index("lme_embed_cache.py") < section.index("--embed-cache artifacts/embed_cache")


# -- shared GPU embedding server mode ---------------------------------------------


def _server_fixture():
    import threading

    from scripts.lme_embed_server import EmbedHTTPServer, MicroBatcher

    def model(texts):
        return [[0.1] * 768 for _ in texts]

    batcher = MicroBatcher(model, max_batch_texts=8, max_wait_ms=1, max_batch_chars=10**6)
    batcher.start()
    server = EmbedHTTPServer(("127.0.0.1", 0), batcher, info={
        "model_id": "nomic-ai/nomic-embed-text-v1.5", "dim": 768, "device": "cuda",
        "providers": ["CUDAExecutionProvider"], "precision": "fp32"})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, batcher, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def embed_server():
    server, batcher, url = _server_fixture()
    yield url
    server.shutdown()
    server.server_close()
    batcher.stop()


def test_server_device_is_allowed_for_shards_and_hides_cuda():
    assert resolve_live_embed_device("server", shards=4) == "server"
    assert resolve_live_embed_device("server", shards=1) == "server"
    env = {"CUDA_VISIBLE_DEVICES": "0"}
    apply_live_embed_env("server", env)
    assert env["CUDA_VISIBLE_DEVICES"] == ""


def test_prepare_server_mode_seeds_the_shared_embedder_without_loading_any_model(
        fake_fastembed, embed_server):
    from scripts.lme_embed_client import ServerEmbedder

    emb = prepare_live_embedder("", "nomic-embed-text", 768, device="server",
                                server_url=embed_server)
    assert isinstance(emb, ServerEmbedder)
    assert get_shared_embedder("", "nomic-embed-text", 768) is emb
    assert fake_fastembed.calls == []  # no shard-side model, CPU or CUDA
    assert asyncio.run(emb.embed_text("hello")) is not None


def test_prepare_server_mode_fails_closed_when_the_server_is_down(fake_fastembed):
    with pytest.raises(SystemExit, match="embed_server_unreachable"):
        prepare_live_embedder("", "nomic-embed-text", 768, device="server",
                              server_url="http://127.0.0.1:9", server_timeout_s=0.5)
    assert fake_fastembed.calls == []


def test_prepare_server_mode_requires_a_url(fake_fastembed):
    with pytest.raises(SystemExit, match="--embed-server"):
        prepare_live_embedder("", "nomic-embed-text", 768, device="server")


def test_ingest_server_flags_and_validation(monkeypatch, tmp_path):
    ingest = _load_ingest(monkeypatch, tmp_path, [])
    ok = ingest.parse_args(["--shards", "4", "--shard-index", "0", "--embed-cache", "x",
                            "--live-embed-device", "server",
                            "--embed-server", "http://127.0.0.1:8791"])
    ingest.validate_args(ok)
    assert ok.live_memo_size == 20000 and ok.embed_server_fallback is None
    assert ingest.effective_live_device(ok) == "server"
    no_url = ingest.parse_args(["--shards", "2", "--shard-index", "0", "--embed-cache", "x",
                                "--live-embed-device", "server"])
    with pytest.raises(SystemExit, match="--embed-server"):
        ingest.validate_args(no_url)
    stray = ingest.parse_args(["--embed-server", "http://127.0.0.1:8791"])
    with pytest.raises(SystemExit, match="server"):
        ingest.validate_args(stray)
    fb = ingest.parse_args(["--embed-server-fallback", "cpu"])
    with pytest.raises(SystemExit, match="server"):
        ingest.validate_args(fb)
    remote = ingest.parse_args(["--live-embed-device", "server",
                                "--embed-server", "http://10.0.0.5:8791"])
    with pytest.raises(SystemExit, match="loopback"):
        ingest.validate_args(remote)


def test_build_provider_in_server_mode_keeps_cuda_hidden_and_loads_no_shard_model(
        monkeypatch, tmp_path, fake_fastembed, embed_server):
    ingest = _load_ingest(monkeypatch, tmp_path,
                          ["--shards", "2", "--shard-index", "1", "--live-embed-device", "server"])
    assert os.environ["CUDA_VISIBLE_DEVICES"] == ""

    class FakeProvider:
        def __init__(self, config):
            self.config = config

    monkeypatch.setattr(ingest, "HybridAgeMemoryProvider", FakeProvider)
    cfg = types.SimpleNamespace(embed_url="", embed_model="nomic-embed-text", embed_dim=768)
    args = ingest.parse_args(["--shards", "2", "--shard-index", "1", "--embed-cache", "x",
                              "--live-embed-device", "server", "--embed-server", embed_server])
    provider = ingest.build_provider(cfg, args)
    assert provider.config is cfg
    assert fake_fastembed.calls == []


def test_server_errors_during_a_question_fail_it_closed_with_a_reason_code(monkeypatch, tmp_path):
    ingest = _load_ingest(monkeypatch, tmp_path, [])

    class Inner:
        def __init__(self):
            self.errors = 0
            self.unrecovered = None

        def client_stats(self):
            out = {"errors": self.errors}
            if self.unrecovered is not None:
                out["unrecovered_errors"] = self.unrecovered
            return out

    class Wrapper:
        def __init__(self):
            self.inner = Inner()

    w = Wrapper()
    before = ingest.server_error_count(w)
    assert ingest.server_failure_reason(w, before) is None
    w.inner.errors += 2
    assert ingest.server_failure_reason(w, before) == "embed_server_error"
    assert ingest.server_error_count(None) == 0
    # a bare server client (no --embed-cache wrapper) is monitored too
    assert ingest.server_error_count(w.inner) == 2
    # an error the opt-in CPU fallback recovered does not fail the question
    w.inner.unrecovered = 0
    assert ingest.server_failure_reason(w, 0) is None
    assert ingest.server_failure_reason(None, 0) is None


def test_profile_records_server_latency_batches_memo_and_live_counts_by_kind(monkeypatch, tmp_path):
    ingest = _load_ingest(monkeypatch, tmp_path, [])
    from scripts.lme_ingest_tools import StageProfiler

    class Inner:
        def client_stats(self):
            return {"url": "http://127.0.0.1:8791", "requests": 3, "texts": 9, "errors": 0,
                    "failed_texts": 0, "fallback_embeds": 0, "fallback": "off",
                    "latency_ms": {"mean": 12.0, "p50": 10.0, "p95": 30.0, "max": 31.0},
                    "batch_texts": {"mean": 3.0, "p50": 3.0, "max": 5}}

        def fetch_server_stats(self):
            return {"model_calls": 2, "max_batch": 7}

    class Wrapper:
        inner = Inner()

        def stats(self):
            return {"hits": 5, "misses": 9, "live_failed": 0, "live_calls": 3,
                    "live_by_kind": {"turn": 1, "noun_label": 5, "claim": 3},
                    "memo": {"hits": 4, "misses": 9, "size": 9, "max_size": 20000,
                             "evictions": 0}}

    args = ingest.parse_args(["--profile", "--profile-arm", "T"])
    dest = ingest.write_profile(args, StageProfiler(), landed_total=0, sync_commit="off",
                                cache_embedder=Wrapper(), live_device="server", coverage=None)
    report = json.loads(Path(dest).read_text())
    assert report["live_embed_device"] == "server"
    assert report["embed_server"]["client"]["latency_ms"]["p95"] == 30.0
    assert report["embed_server"]["client"]["batch_texts"]["max"] == 5
    assert report["embed_server"]["server"] == {"model_calls": 2, "max_batch": 7}
    assert report["embed_cache"]["live_by_kind"] == {"turn": 1, "noun_label": 5, "claim": 3}
    assert report["embed_cache"]["memo"]["hits"] == 4


def test_runbook_arm_c3_order_and_flags():
    book = (SCRIPTS.parent / "RUNBOOK.md").read_text()
    c3 = book[book.index("## Arm C3"):]
    for needle in ("lme_embed_server.py", "--device cuda", "--check", "--live-embed-device server",
                   "--embed-server http://127.0.0.1:", "hermes_memory_eval_lmeprof_c3",
                   "artifacts/prof-c3", "--profile-arm C3", "lme_embed_parity.py"):
        assert needle in c3, needle
    code = c3[c3.index("```bash"):]
    assert code.index("--device cuda") < code.index("lme_embed_server.py") < code.index("--shards 4")
    assert "never falls back" in book or "no silent fallback" in book


def test_profile_reports_a_bare_server_client_when_there_is_no_cache(monkeypatch, tmp_path):
    ingest = _load_ingest(monkeypatch, tmp_path, [])
    from scripts.lme_ingest_tools import StageProfiler

    class Bare:
        def client_stats(self):
            return {"errors": 0, "requests": 1}

    args = ingest.parse_args(["--profile", "--profile-arm", "T"])
    dest = ingest.write_profile(args, StageProfiler(), landed_total=0, sync_commit="off",
                                cache_embedder=None, live_device="server", coverage=None,
                                live_embedder=Bare())
    report = json.loads(Path(dest).read_text())
    assert report["embed_server"]["client"] == {"errors": 0, "requests": 1}
    assert report["embed_cache"] == "off"
