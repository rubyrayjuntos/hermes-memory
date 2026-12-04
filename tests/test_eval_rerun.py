"""Re-run prep: resource sampler, CPU-only switch, committed artifacts.

These tests do not ingest LongMemEval and do not call a hosted model.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from scripts.eval_answer_only import NOT_MEASURED
from scripts.eval_rerun import (
    COMMITTED_KINDS,
    ResourceSampler,
    apply_cpu_only,
    completion_namespace,
    publish_checkpoint,
    publish_retrieval_trace,
    read_proc_peak_rss,
    shadow_row,
    wrap_phase,
    write_committed,
)

REPO = Path(__file__).resolve().parents[1]
RUN = REPO / "docs" / "evals" / "longmemeval" / "500_run"


def test_sampler_tracks_peak_rss_and_leaves_vram_unmeasured_without_nvidia():
    readings = iter([100, 250, 180])
    sampler = ResourceSampler(rss_reader=lambda: next(readings), vram_reader=lambda: NOT_MEASURED)
    sampler.sample()
    sampler.sample()
    sampler.sample()
    report = sampler.report()
    assert report["peak_ram"] == 250
    assert report["peak_vram"] == NOT_MEASURED


def test_sampler_tracks_peak_vram_when_the_reader_returns_numbers():
    readings = iter([10, 40])
    sampler = ResourceSampler(rss_reader=lambda: 5, vram_reader=lambda: next(readings))
    sampler.sample()
    sampler.sample()
    assert sampler.report()["peak_vram"] == 40
    assert sampler.report()["peak_ram"] == 5


def test_proc_peak_rss_is_measured_on_linux_and_unmeasured_without_proc(monkeypatch, tmp_path):
    if Path("/proc/self/status").is_file():
        value = read_proc_peak_rss()
        assert isinstance(value, int) and value > 0
    missing = tmp_path / "no-such-status"
    monkeypatch.setattr("scripts.eval_rerun._PROC_STATUS", missing)
    assert read_proc_peak_rss() == NOT_MEASURED


def test_cpu_only_switch_hides_cuda_and_names_the_arm():
    env = apply_cpu_only({"CUDA_VISIBLE_DEVICES": "0", "PATH": "/usr/bin"})
    assert env["CUDA_VISIBLE_DEVICES"] == ""
    assert env["LME_MACHINE"] == "CPU-only on T1000 host"
    assert env["PATH"] == "/usr/bin"


def test_wrap_phase_samples_around_the_work_and_writes_a_resource_log(tmp_path):
    seen = []
    sampler = ResourceSampler(rss_reader=lambda: 12, vram_reader=lambda: NOT_MEASURED)
    log_path = tmp_path / "resource_log.json"

    def work():
        seen.append("ran")
        return "ok"

    result, report = wrap_phase(
        "ingest",
        work,
        sampler=sampler,
        machine="Ray's Quadro T1000 4 GB",
        cpu_only=False,
        log_path=log_path,
    )
    assert result == "ok"
    assert seen == ["ran"]
    assert report["phase"] == "ingest"
    assert report["peak_ram"] == 12
    assert report["peak_vram"] == NOT_MEASURED
    assert report["machine"] == "Ray's Quadro T1000 4 GB"
    saved = json.loads(log_path.read_text())
    assert saved["phase"] == "ingest"


def test_wrap_phase_records_vram_that_peaks_during_the_work():
    import time

    calls = {"n": 0}

    def vram():
        calls["n"] += 1
        return 1 if calls["n"] <= 2 else 40

    def work():
        deadline = time.monotonic() + 1
        while calls["n"] <= 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        calls["during"] = calls["n"]

    sampler = ResourceSampler(rss_reader=lambda: 5, vram_reader=vram)
    _result, report = wrap_phase(
        "ingest",
        work,
        sampler=sampler,
        machine="Ray's Quadro T1000 4 GB",
        cpu_only=False,
        log_path=None,
        sample_interval_s=0.01,
    )
    assert calls["during"] > 2
    assert report["peak_vram"] == 40


def test_cpu_only_answer_namespace_is_separate_from_the_gpu_trace():
    assert completion_namespace("tiered_on", cpu_only=False) == "tiered_on"
    assert completion_namespace("tiered_on", cpu_only=True) == "tiered_on__cpu"


def test_committed_namespaces_do_not_overwrite_and_resume_merges(tmp_path):
    write_committed(
        tmp_path,
        "retrieval_traces",
        {"traces": [{"question_id": "a", "turn_ids": [1]}]},
        namespace="tiered_off",
        merge_key="question_id",
    )
    write_committed(
        tmp_path,
        "retrieval_traces",
        {"traces": [{"question_id": "b", "turn_ids": [2]}]},
        namespace="tiered_on",
        merge_key="question_id",
    )
    off = json.loads((tmp_path / "committed" / "retrieval_traces_tiered_off.json").read_text())
    on = json.loads((tmp_path / "committed" / "retrieval_traces_tiered_on.json").read_text())
    assert [row["question_id"] for row in off["traces"]] == ["a"]
    assert [row["question_id"] for row in on["traces"]] == ["b"]
    write_committed(
        tmp_path,
        "retrieval_traces",
        {"traces": [{"question_id": "c", "turn_ids": [3]}]},
        namespace="tiered_off",
        merge_key="question_id",
    )
    off = json.loads((tmp_path / "committed" / "retrieval_traces_tiered_off.json").read_text())
    assert [row["question_id"] for row in off["traces"]] == ["a", "c"]


def test_tiered_answer_counts_landings_without_the_provider_pool():
    text = (RUN / "scripts" / "lme_generate_tiered.py").read_text()
    before_loop = text.split("for qid in remaining", 1)[0]
    assert "read_landing_counts" in before_loop
    assert "provider.pool" not in before_loop
    assert 'completion_namespace' in text


def test_wrap_phase_cpu_only_sets_the_env_it_is_given():
    env = {"CUDA_VISIBLE_DEVICES": "0"}
    sampler = ResourceSampler(rss_reader=lambda: 1, vram_reader=lambda: NOT_MEASURED)
    _result, report = wrap_phase(
        "answer",
        lambda: None,
        sampler=sampler,
        machine="Ray's Quadro T1000 4 GB",
        cpu_only=True,
        log_path=None,
        env=env,
    )
    assert env["CUDA_VISIBLE_DEVICES"] == ""
    assert report["machine"] == "CPU-only on T1000 host"
    assert report["cpu_only"] is True


def test_committed_set_rejects_raw_haystack_and_writes_the_allowed_kinds(tmp_path):
    with pytest.raises(ValueError, match="raw"):
        publish_retrieval_trace(
            {
                "question_id": "q1",
                "turn_ids": [1],
                "turn_hashes": ["ab" * 32],
                "summaries": ["a short summary"],
                "content": "raw haystack turn",
            }
        )
    trace = publish_retrieval_trace(
        {
            "question_id": "q1",
            "turn_ids": [1, 2],
            "turn_hashes": ["ab" * 32, "cd" * 32],
            "summaries": ["owner lives in the city", "the review moved"],
        }
    )
    assert set(trace) == {"question_id", "turn_ids", "turn_hashes", "summaries"}
    path = write_committed(tmp_path, "retrieval_traces", {"traces": [trace]})
    assert path == tmp_path / "committed" / "retrieval_traces.json"
    assert json.loads(path.read_text())["traces"][0]["turn_ids"] == [1, 2]
    with pytest.raises(ValueError, match="kind"):
        write_committed(tmp_path, "full_text", {"traces": []})
    assert set(COMMITTED_KINDS) == {
        "judgments",
        "per_question_metrics",
        "retrieval_traces",
        "ingest_checkpoint",
        "resource_log",
        "ingest_profile",
    }


def test_checkpoint_metadata_rejects_turn_text():
    clean = publish_checkpoint(
        {
            "done": {
                "q1": {
                    "order": 1,
                    "owner": "lme500_q001_q1",
                    "n_turns": 4,
                    "fed": 4,
                    "seconds": 1.5,
                    "owner_landed_count": 4,
                }
            },
            "owner_map": {"q1": "lme500_q001_q1"},
        }
    )
    assert clean["done"]["q1"]["n_turns"] == 4
    with_cache = publish_checkpoint({
        "done": {"q1": {"order": 1, "extraction_parked_jobs": 0, "note": "dropped"}},
        "owner_map": {},
        "embed_cache": {"cache_sha256": "ab" * 32, "hits": 9, "misses": 1,
                        "cache_count": 10, "device": "cpu", "precision": "fp32"},
        "synchronous_commit": "off",
        "shards": 4,
    })
    assert with_cache["done"]["q1"] == {"order": 1, "extraction_parked_jobs": 0}
    assert with_cache["embed_cache"]["cache_sha256"] == "ab" * 32
    assert with_cache["synchronous_commit"] == "off"
    assert with_cache["shards"] == 4
    with pytest.raises(ValueError, match="raw"):
        publish_checkpoint({"done": {"q1": {"content": "raw haystack turn"}}})


def test_shadow_row_is_summary_and_hash_only():
    row = shadow_row(summary="count of visits", content_hash="ab" * 32, turn_id=7)
    assert row == {
        "turn_id": 7,
        "summary": "count of visits",
        "content_hash": "ab" * 32,
    }
    with pytest.raises(TypeError):
        shadow_row(
            summary="count of visits",
            content_hash="ab" * 32,
            turn_id=7,
            content="raw haystack turn",
        )
    with pytest.raises(ValueError, match="summary"):
        shadow_row(summary="x" * 281, content_hash="ab" * 32, turn_id=7)


def test_gitignore_tracks_only_the_committed_artifact_exception():
    gitignore = REPO / ".gitignore"
    text = gitignore.read_text()
    assert "docs/evals/longmemeval/500_run/artifacts/**" in text
    assert "!docs/evals/longmemeval/500_run/artifacts/committed/**" in text
    ignored = subprocess.run(
        [
            "git",
            "check-ignore",
            "-q",
            "docs/evals/longmemeval/500_run/artifacts/lme_traces/tiered_on.jsonl",
        ],
        cwd=REPO,
    )
    assert ignored.returncode == 0
    kept = subprocess.run(
        [
            "git",
            "check-ignore",
            "-q",
            "docs/evals/longmemeval/500_run/artifacts/committed/README.md",
        ],
        cwd=REPO,
    )
    assert kept.returncode != 0


def test_config_points_at_v102_and_the_new_eval_database():
    cfg = json.loads((RUN / "config.json").read_text())
    assert cfg["hermes_memory_tag"] == "v1.0.2"
    assert cfg["hermes_memory_commit"] == "42a5f4897bb81d544c91f302de10a504b84a8615"
    assert cfg["eval_database"]["name"] == "hermes_memory_eval_lme500_v102"
    assert cfg["eval_database"]["previous_database_kept"] == "hermes_memory_eval_longmemeval_500"
    host = cfg["eval_database"]["host"]
    assert "5452" not in host
    assert "5450" not in host
    assert cfg["baseline_min_similarity"] == 0.58
    assert cfg["v102_rerun_status"] == NOT_MEASURED


def test_ingest_and_answer_scripts_wrap_the_sampler_and_do_not_price_the_trace():
    ingest = (RUN / "scripts" / "lme_full_ingest.py").read_text()
    tiered = (RUN / "scripts" / "lme_generate_tiered.py").read_text()
    generate = (RUN / "scripts" / "lme_generate.py").read_text()
    judge = (RUN / "scripts" / "lme_judge.py").read_text()
    assert "wrap_phase" in ingest
    assert "--cpu-only" in ingest
    assert "validate_harness_dsn" in ingest
    assert "wrap_phase" in tiered
    assert "apply_baseline" in tiered
    assert "reported_cost" in tiered
    assert "wrap_phase" in generate
    assert "reported_cost" in generate
    assert "reported_cost" in judge
    for text in (tiered, generate, judge):
        assert "* 2.0 +" not in text
        assert "* 2.5 +" not in text


def test_runbook_commands_target_the_eval_database_only():
    book = (RUN / "RUNBOOK.md").read_text()
    assert "hermes_memory_eval_lme500_v102" in book
    assert "python scripts/migrate.py --dsn" in book
    assert "pg_dump" in book
    assert "hermes_memory_eval_lme500_v102" in book.split("pg_dump", 1)[1][:500]
    assert "CUDA_VISIBLE_DEVICES" in book
    assert "--cpu-only" in book
    assert "lme_full_ingest.py" in book
    assert "not measured yet" in book
    assert "127.0.0.1:5450" not in book
    assert "127.0.0.1:5452" not in book
    assert "hermes_memory_installed" in book


def test_runbook_documents_the_fast_ingest_path_and_profiling_recipe():
    import re

    book = (RUN / "RUNBOOK.md").read_text()
    assert "scripts/lme_embed_cache.py" in book
    assert "--embed-cache" in book
    assert "--shards" in book and "--shard-index" in book and "--merge-shards" in book
    assert "synchronous_commit = off" in book
    for line in book.splitlines():
        if "ALTER DATABASE" in line:
            name = line.split("ALTER DATABASE", 1)[1].split()[0]
            assert re.search(r"(^|_)eval($|_)", name), line
    assert "extraction drain gate" in book.lower()
    assert "profile_8_questions.json" in book
    for arm in ("--profile-arm A", "--profile-arm B", "--profile-arm C"):
        assert arm in book
    assert "fastembed" in book and "CPU" in book
    assert "--device cuda" in book and "fp32" in book
    assert book.count("pg_dump") >= 2
    for port in ("5450", "5452"):
        assert f":{port}/" not in book and f"127.0.0.1:{port}" not in book
