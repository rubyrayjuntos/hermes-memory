"""Every-PR smoke for the answer-only harness.

No hosted model, no database connection, no network. The live ~30-question
smoke is manual or weekly and is not this module.
"""
from __future__ import annotations

import inspect
import json

import pytest
from scripts.eval_answer_only import (
    ACCESSIBILITY_KEYS,
    NOT_MEASURED,
    apply_baseline,
    assert_answer_only,
    build_report,
    count_memory_llm_calls,
    landing_counts_from_row,
    machine_label,
    main,
    record_api_usage,
    refuse_if_head_missing,
    run_landing_gate,
    validate_harness_dsn,
    write_harness_json,
)
from scripts.eval_live_smoke import main as live_smoke_main


def test_harness_refuses_hermes_memory_before_connect():
    def connect(_dsn):
        raise AssertionError("connected")

    with pytest.raises(SystemExit, match="hermes_memory"):
        main(
            [
                "--dsn",
                "postgres://hermes@127.0.0.1:5453/hermes_memory",
                "--fixture-landed",
                "98",
                "--fixture-landable",
                "100",
            ],
            connect=connect,
            answer=lambda _q: {},
        )


def test_harness_accepts_longmemeval_500_and_refuses_release_gate():
    assert (
        validate_harness_dsn(
            "postgres://hermes@127.0.0.1:5453/hermes_memory_eval_longmemeval_500"
        )
        == "hermes_memory_eval_longmemeval_500"
    )
    with pytest.raises(SystemExit):
        validate_harness_dsn("postgres://hermes@127.0.0.1:5453/hermes_release_gate_x")


def test_harness_refuses_ports_5450_and_5452_and_installed_database():
    with pytest.raises(SystemExit, match="port 5450"):
        validate_harness_dsn("postgres://hermes@127.0.0.1:5450/hermes_memory_eval")
    with pytest.raises(SystemExit, match="port 5452"):
        validate_harness_dsn(
            "postgres://hermes@127.0.0.1:5452/hermes_memory_eval_lme500_v102"
        )
    with pytest.raises(SystemExit, match="hermes_memory_installed"):
        validate_harness_dsn(
            "postgres://hermes@127.0.0.1:5453/hermes_memory_installed"
        )


def test_reuse_dsn_is_rejected_before_connect():
    def connect(_dsn):
        raise AssertionError("connected")

    dsn = "postgres://hermes@127.0.0.1:5453/hermes_memory_eval_lme500_v102"
    for flag in ("--reuse-dsn", "--reuse_dsn"):
        with pytest.raises(SystemExit, match="reuse-dsn"):
            main(
                ["--dsn", dsn, flag, "--fixture-landed", "98", "--fixture-landable", "100"],
                connect=connect,
                answer=lambda _q: {},
            )


def test_landing_gate_97_of_100_exits_before_the_answer_stub():
    def answer(_q):
        raise AssertionError("answer stub called")

    with pytest.raises(SystemExit, match="97"):
        run_landing_gate(landed=97, landable=100, answer=answer, questions=["q1"])


def test_landing_gate_98_of_100_calls_the_answer_stub():
    seen = []

    def answer(question):
        seen.append(question)
        return {"usage": {"prompt_tokens": 4, "completion_tokens": 2, "cost": 0.01}}

    result = run_landing_gate(landed=98, landable=100, answer=answer, questions=["q1"])
    assert seen == ["q1"]
    assert result["questions"][0]["prompt_tokens"] == 4
    assert result["questions"][0]["cost"] == 0.01


def test_vertex_fraction_does_not_block_a_passing_embedding_gate():
    seen = []
    run_landing_gate(
        landed=98,
        landable=100,
        answer=lambda q: seen.append(q) or {"usage": {}},
        questions=["q1"],
        vertex_fraction=0.0,
    )
    assert seen == ["q1"]


def test_landing_sql_row_returns_landed_then_landable():
    # The SELECT lists landable first, then landed.
    assert landing_counts_from_row((100, 98)) == (98, 100)


def test_zero_landable_rows_exit_before_the_answer_stub():
    def answer(_q):
        raise AssertionError("answer stub called")

    with pytest.raises(SystemExit, match="landable=0"):
        run_landing_gate(landed=0, landable=0, answer=answer, questions=["q1"])


def test_missing_migration_head_exits_without_applying_migrations():
    applied = {"called": False}

    def apply_migrations():
        applied["called"] = True

    with pytest.raises(SystemExit, match="V24"):
        refuse_if_head_missing(
            applied_versions=["V1"],
            expected=["V1", "V24"],
            apply_migrations=apply_migrations,
        )
    assert applied["called"] is False


def test_answer_only_refuses_writes_and_a_changed_conversation_count():
    assert_answer_only(before=10, after=10, write_attempted=False)
    with pytest.raises(SystemExit, match="conversation"):
        assert_answer_only(before=10, after=10, write_attempted=True)
    with pytest.raises(SystemExit, match="count"):
        assert_answer_only(before=10, after=11, write_attempted=False)


def test_json_writer_rejects_a_turn_body(tmp_path):
    dest = tmp_path / "out.json"
    with pytest.raises(ValueError, match="raw"):
        write_harness_json({"question_id": "q1", "body": "the raw haystack turn"}, dest)
    assert not dest.exists()


def test_accessibility_keys_default_to_not_measured_yet():
    report = build_report(machine=None, collected=None, llm_calls_made=0, questions=[])
    assert set(report["accessibility"]) == set(ACCESSIBILITY_KEYS)
    assert set(report["accessibility"].values()) == {NOT_MEASURED}
    assert NOT_MEASURED == "not measured yet"
    assert report["machine"] == NOT_MEASURED


def test_collected_accessibility_value_is_kept():
    report = build_report(
        machine="Ray's Quadro T1000 4 GB",
        collected={"retrieval_latency": 0.18, "llm_calls_per_100_turns": 0},
        llm_calls_made=0,
        questions=[],
    )
    assert report["machine"] == "Ray's Quadro T1000 4 GB"
    assert report["accessibility"]["retrieval_latency"] == 0.18
    assert report["accessibility"]["llm_calls_per_100_turns"] == 0
    assert report["accessibility"]["peak_vram"] == NOT_MEASURED
    assert report["accessibility"]["per_module_gain"] == NOT_MEASURED


def test_eight_to_sixteen_gb_machine_is_not_measured_yet():
    assert machine_label("8-16 GB") == NOT_MEASURED
    assert machine_label("CPU-only on T1000 host") == "CPU-only on T1000 host"


def test_records_tokens_latency_and_api_cost_without_a_price_sheet():
    row = record_api_usage(
        {"usage": {"prompt_tokens": 11, "completion_tokens": 7, "cost": 0.02}},
        latency_s=0.4,
    )
    assert row == {
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "latency_s": 0.4,
        "cost": 0.02,
    }
    omitted = record_api_usage(
        {"usage": {"prompt_tokens": 11, "completion_tokens": 7}},
        latency_s=0.4,
    )
    assert omitted["prompt_tokens"] == 11
    assert omitted["cost"] == NOT_MEASURED
    assert omitted["latency_s"] == 0.4


def test_baseline_makes_no_extra_llm_call_and_counts_the_calls_made():
    class Cfg:
        retrieval_mode = "hybrid"
        extract_mode = "rules_then_model"
        extract_url = "http://127.0.0.1:9"
        extract_model = "some-model"
        min_similarity = 0.55

    cfg = Cfg()
    invoked = []
    apply_baseline(cfg)
    calls = count_memory_llm_calls(cfg, lambda: invoked.append("llm"))
    assert cfg.retrieval_mode == "vector"
    assert cfg.extract_mode == "rules_only"
    assert cfg.extract_url == ""
    assert cfg.extract_model == ""
    assert cfg.min_similarity == 0.58
    assert set(cfg.optional_modules.values()) == {False}
    assert calls == 0
    assert invoked == []

    other = Cfg()
    assert count_memory_llm_calls(other, lambda: invoked.append("llm")) == 1
    assert invoked == ["llm"]


def test_fixture_smoke_does_not_connect_or_import_a_hosted_client(tmp_path):
    source = inspect.getsource(__import__("scripts.eval_answer_only", fromlist=["main"]))
    assert "import requests" not in source
    assert "openrouter" not in source.lower()

    def connect(_dsn):
        raise AssertionError("connected")

    seen = []

    def answer(question):
        seen.append(question)
        return {"usage": {"prompt_tokens": 3, "completion_tokens": 1, "cost": 0.001}}

    dest = tmp_path / "smoke.json"
    code = main(
        [
            "--dsn",
            "postgres://hermes@127.0.0.1:5453/hermes_memory_eval_lme500_v102",
            "--fixture-landed",
            "98",
            "--fixture-landable",
            "100",
            "--machine",
            "Ray's Quadro T1000 4 GB",
            "--questions",
            "1",
            "--json-out",
            str(dest),
        ],
        connect=connect,
        answer=answer,
    )
    assert code == 0
    assert seen == ["fixture-question-1"]
    payload = json.loads(dest.read_text())
    assert payload["baseline"]["llm_calls_made"] == 0
    assert payload["baseline"]["retrieval_mode"] == "vector"
    assert payload["questions"][0]["prompt_tokens"] == 3
    assert "body" not in json.dumps(payload)
    assert set(payload["accessibility"]) == set(ACCESSIBILITY_KEYS)


def test_fixture_97_exits_from_main_before_the_stub():
    def connect(_dsn):
        raise AssertionError("connected")

    def answer(_q):
        raise AssertionError("answer stub called")

    with pytest.raises(SystemExit, match="97"):
        main(
            [
                "--dsn",
                "postgres://hermes@127.0.0.1:5453/hermes_memory_eval_lme500_v102",
                "--fixture-landed",
                "97",
                "--fixture-landable",
                "100",
            ],
            connect=connect,
            answer=answer,
        )


def test_live_smoke_entry_does_not_call_a_hosted_model_from_ci(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert live_smoke_main([]) == 0
    assert live_smoke_main(["--live"]) == 0
