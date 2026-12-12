"""Sprint 3 fixed retrieval sweep arms: arm table, config application, summary.

No network, no database, no hosted model, no dataset text. Rows are synthetic
ids and numbers only.
"""
from __future__ import annotations

import json
import types

import pytest
from scripts.eval_answer_only import NOT_MEASURED, apply_baseline, write_harness_json
from scripts.eval_sweep_arms import (
    ARM_ORDER,
    BASELINE_NAMESPACES,
    SWEEP_ARMS,
    apply_arm,
    arm_namespace,
    build_arm_summary,
    build_sweep_report,
    claims_gate,
    config_record_from_cfg,
    cpu_namespace,
    estimate_arm_cost,
    extract_injected_turn_ids,
    install_injection_cap,
    main,
    max_tokens_for_cap,
    percentile,
    skip_filename,
)

from hermes_memory import tokens as real_tokens
from hermes_memory.config import HybridAgeConfig


def _cfg():
    cfg = HybridAgeConfig()
    apply_baseline(cfg)
    return cfg


def test_arm_list_is_exactly_the_roadmap_and_spec_fixed_arms():
    assert ARM_ORDER == [
        "vector_k_24",
        "vector_k_48",
        "cap_2000",
        "cap_4000",
        "hybrid",
        "combined_k48",
        "quantity_aggregate",
        "quantity_aggregate_4b",
    ]
    assert set(SWEEP_ARMS) == set(ARM_ORDER)
    # tiered on/off are the existing conditions, not new arms.
    assert BASELINE_NAMESPACES == {"tiered_on": "baseline", "tiered_off": "tiered_off"}


def test_every_arm_changes_exactly_one_factor_except_the_combined_arm():
    base = (12, 1080, "vector", True, 0.58, False)

    def tup(a):
        return (a.vector_k, a.injection_cap, a.retrieval_mode, a.tiered_injection, a.min_similarity,
                a.quantity_aggregate)

    for name in ARM_ORDER:
        arm = SWEEP_ARMS[name]
        diffs = sum(1 for x, y in zip(tup(arm), base) if x != y)
        assert diffs == 1, name
    assert tup(SWEEP_ARMS["combined_k48"]) == (48, 1080, "vector", True, 0.58, False)


def test_min_similarity_is_explicit_and_0_58_on_every_arm():
    assert {a.min_similarity for a in SWEEP_ARMS.values()} == {0.58}


def test_apply_arm_sets_only_the_arm_factors_on_top_of_baseline():
    cfg = _cfg()
    before = (cfg.extract_mode, cfg.extract_url, cfg.extract_model, dict(cfg.optional_modules))
    apply_arm(cfg, SWEEP_ARMS["vector_k_48"])
    assert cfg.vector_k == 48
    assert cfg.retrieval_mode == "vector"
    assert cfg.tiered_injection is True
    assert cfg.min_similarity == 0.58
    assert cfg.max_tokens == 1200
    assert (cfg.extract_mode, cfg.extract_url, cfg.extract_model, cfg.optional_modules) == before


def test_apply_arm_hybrid_sets_retrieval_mode_only():
    cfg = _cfg()
    apply_arm(cfg, SWEEP_ARMS["hybrid"])
    assert cfg.retrieval_mode == "hybrid"
    assert cfg.vector_k == 12
    assert cfg.tiered_injection is True
    assert all(v is False for v in cfg.optional_modules.values())


def test_max_tokens_for_cap_round_trips_through_the_real_cap_function():
    for cap in (1080, 2000, 4000):
        mt = max_tokens_for_cap(cap)
        assert real_tokens.injection_token_cap(mt, hard_cap=10**6) == cap
    assert max_tokens_for_cap(1080) == 1200


def test_install_injection_cap_raises_the_hard_cap_and_is_restorable(monkeypatch):
    fake = types.SimpleNamespace(INJECTION_HARD_CAP=1200, TOKENIZER_SLACK=0.9)

    def cap_fn(max_tokens, hard_cap=1200):
        return max(1, int(min(int(max_tokens), int(hard_cap)) * 0.9))

    fake.injection_token_cap = cap_fn
    restore = install_injection_cap(fake, 2000)
    assert fake.INJECTION_HARD_CAP >= 2223
    assert fake.injection_token_cap(max_tokens_for_cap(2000)) == 2000
    restore()
    assert fake.INJECTION_HARD_CAP == 1200
    assert fake.injection_token_cap(5000) == 1080


def test_apply_arm_cap_2000_raises_the_real_cap_inside_the_process(monkeypatch):
    monkeypatch.setattr(real_tokens, "INJECTION_HARD_CAP", real_tokens.INJECTION_HARD_CAP)
    monkeypatch.setattr(
        real_tokens, "injection_token_cap", real_tokens.injection_token_cap
    )
    defaults_before = real_tokens.injection_token_cap.__defaults__
    cfg = _cfg()
    restore = apply_arm(cfg, SWEEP_ARMS["cap_2000"])
    try:
        assert real_tokens.injection_token_cap(cfg.max_tokens) == 2000
    finally:
        restore()
    assert real_tokens.injection_token_cap.__defaults__ == defaults_before
    assert real_tokens.injection_token_cap(1200) == 1080


def test_apply_arm_for_a_1080_cap_does_not_touch_the_token_module():
    defaults_before = real_tokens.injection_token_cap.__defaults__
    cfg = _cfg()
    restore = apply_arm(cfg, SWEEP_ARMS["combined_k48"])
    restore()
    assert real_tokens.injection_token_cap.__defaults__ == defaults_before
    assert cfg.max_tokens == 1200
    assert cfg.vector_k == 48


def test_apply_baseline_is_unchanged_by_this_module():
    cfg = HybridAgeConfig()
    cfg.retrieval_mode = "hybrid"
    cfg.min_similarity = 0.55
    apply_baseline(cfg)
    assert cfg.retrieval_mode == "vector"
    assert cfg.min_similarity == 0.58
    assert cfg.vector_k == 12


def test_arm_namespaces_do_not_collide_with_the_existing_conditions():
    names = {arm_namespace(n) for n in ARM_ORDER}
    assert len(names) == len(ARM_ORDER)
    assert names.isdisjoint({"no_memory", "tiered_off", "tiered_on", "full_context"})
    assert arm_namespace("hybrid") == "sweep_hybrid"


def test_extract_injected_turn_ids_reads_spans_and_hybrid_fact_spans():
    text = (
        '<span id="11" a="b">x</span> <span id="12">y</span>'
        '<fact id="c1" spans="13,14" when="">f</fact>'
        '<grounded_facts spans="13,14,15">'
    )
    assert extract_injected_turn_ids(text) == [11, 12, 13, 14, 15]
    assert extract_injected_turn_ids("") == []
    assert extract_injected_turn_ids('<fact id="c" spans="" when="">f</fact>') == []


def test_percentile_is_nearest_rank():
    assert percentile([], 95) == NOT_MEASURED
    assert percentile([5.0], 95) == 5.0
    values = [float(i) for i in range(1, 101)]
    assert percentile(values, 50) == 50.0
    assert percentile(values, 95) == 95.0


def test_claims_gate_skips_hybrid_when_the_database_has_no_claims():
    assert claims_gate(0) is not None
    assert "claims" in claims_gate(0)
    assert claims_gate(1) is None


def _trace(qid, **kw):
    row = {
        "question_id": qid,
        "prompt_tokens": 1000,
        "completion_tokens": 100,
        "cost_usd": 0.01,
        "lookup_latency_s": 0.2,
        "injected_tokens_est": 800.0,
        "injected_turn_ids": [1, 2, 3],
        "sessions_injected": 2,
        "evidence_session_recall": 1.0,
        "evidence_turn_recall": 0.5,
    }
    row.update(kw)
    return row


def _judge(qid, qtype, ok, **kw):
    row = {
        "question_id": qid,
        "question_type": qtype,
        "label_correct": ok,
        "prompt_tokens": 200,
        "completion_tokens": 2,
        "cost_usd": 0.001,
    }
    row.update(kw)
    return row


def test_build_arm_summary_computes_every_published_field():
    traces = [
        _trace("q1", lookup_latency_s=0.1),
        _trace("q2", lookup_latency_s=0.3, evidence_session_recall=0.5),
        _trace("q3", lookup_latency_s=0.2, evidence_session_recall=None),
        _trace("q4", lookup_latency_s=0.4),
    ]
    judged = [
        _judge("q1", "multi-session", True),
        _judge("q2", "multi-session", False),
        _judge("q3", "temporal-reasoning", True),
        _judge("q4", "temporal-reasoning", True),
    ]
    arm = SWEEP_ARMS["vector_k_48"]
    out = build_arm_summary("vector_k_48", arm, traces, judged, full_span_cap=4, pointer_cap=15)
    assert out["arm"] == "vector_k_48"
    assert out["config"]["vector_k"] == 48
    assert out["config"]["injection_cap"] == 1080
    assert out["config"]["min_similarity"] == 0.58
    assert out["config"]["full_span_cap"] == 4
    assert out["questions_run"] == 4
    assert out["questions_judged"] == 4
    assert out["answer_tokens"] == {"in": 4000, "out": 400}
    assert out["judge_tokens"] == {"in": 800, "out": 8}
    assert out["answer_cost_usd"] == pytest.approx(0.04)
    assert out["judge_cost_usd"] == pytest.approx(0.004)
    assert out["prefetch_latency_s"]["p50"] == 0.2
    assert out["prefetch_latency_s"]["p95"] == 0.4
    assert out["embed_latency_s"] == NOT_MEASURED
    cov = out["retrieval_completeness"]
    assert cov["questions_with_gold_sessions"] == 3
    assert cov["gold_sessions_all_injected"] == 2
    assert cov["gold_session_coverage"] == pytest.approx(2 / 3)
    assert cov["mean_session_recall"] == pytest.approx((1.0 + 0.5 + 1.0) / 3)
    assert out["accuracy"]["overall"] == pytest.approx(0.75)
    assert out["accuracy"]["by_question_type"]["multi-session"] == {
        "n": 2, "correct": 1, "accuracy": 0.5,
    }
    assert out["accuracy"]["by_question_type"]["temporal-reasoning"]["accuracy"] == 1.0
    assert out["injected"]["mean_spans"] == 3.0
    assert out["injected"]["mean_sessions"] == 2.0
    assert out["model_calls_at_extraction"] == 0
    assert out["complete"] is True


def test_missing_costs_stay_not_measured_yet_and_are_never_invented():
    traces = [_trace("q1", cost_usd=NOT_MEASURED), _trace("q2")]
    judged = [_judge("q1", "multi-session", True, cost_usd=None)]
    out = build_arm_summary("hybrid", SWEEP_ARMS["hybrid"], traces, judged,
                            full_span_cap=4, pointer_cap=15)
    assert out["answer_cost_usd"] == NOT_MEASURED
    assert out["judge_cost_usd"] == NOT_MEASURED
    assert out["complete"] is False
    assert out["questions_run"] == 2 and out["questions_judged"] == 1


def test_empty_arm_reports_not_measured_yet():
    out = build_arm_summary("cap_4000", SWEEP_ARMS["cap_4000"], [], [],
                            full_span_cap=4, pointer_cap=15)
    assert out["questions_run"] == 0
    assert out["accuracy"]["overall"] == NOT_MEASURED
    assert out["prefetch_latency_s"]["p95"] == NOT_MEASURED
    assert out["retrieval_completeness"]["gold_session_coverage"] == NOT_MEASURED


def test_summary_never_carries_hypothesis_or_turn_text():
    traces = [_trace("q1", hypothesis="secret answer text", injected_text="turn body")]
    out = build_arm_summary("hybrid", SWEEP_ARMS["hybrid"], traces, [],
                            full_span_cap=4, pointer_cap=15)
    blob = json.dumps(out)
    assert "secret answer text" not in blob and "turn body" not in blob


def test_report_writer_rejects_raw_turn_text(tmp_path):
    report = build_sweep_report(
        arms=[], meta={"git_sha": "abc", "answer_model": "m", "judge_model": "j"}
    )
    report["arms"] = [{"arm": "x", "content": "a raw turn body"}]
    with pytest.raises(ValueError, match="raw turn text"):
        write_harness_json(report, tmp_path / "r.json")


def test_estimate_arm_cost_is_a_labelled_range_from_the_dry_run():
    base = estimate_arm_cost(SWEEP_ARMS["vector_k_24"], questions=500)
    assert base["basis"].startswith("estimate")
    assert "dryrun_20q_final_report.json" in base["basis"]
    assert base["low_usd"] == pytest.approx(10.75)
    assert base["high_usd"] == pytest.approx(10.75)
    cap2 = estimate_arm_cost(SWEEP_ARMS["cap_2000"], questions=500)
    cap4 = estimate_arm_cost(SWEEP_ARMS["cap_4000"], questions=500)
    assert cap2["low_usd"] == pytest.approx(10.75)
    assert cap2["high_usd"] > 10.75
    assert cap4["high_usd"] > cap2["high_usd"]
    assert estimate_arm_cost(SWEEP_ARMS["hybrid"], questions=100)["low_usd"] == pytest.approx(2.15)


def test_plan_command_prints_arms_without_connecting(capsys):
    assert main(["plan"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [a["arm"] for a in out["arms"]] == ARM_ORDER
    assert all("estimate_usd" in a for a in out["arms"])


def test_main_rejects_reuse_dsn_and_unknown_arms():
    with pytest.raises(SystemExit):
        main(["plan", "--reuse-dsn", "x"])
    with pytest.raises(SystemExit):
        main(["summarize", "--arms", "not_an_arm", "--artifact-dir", "/nonexistent"])


def test_summarize_reads_traces_and_writes_a_report_from_fixture_files(tmp_path):
    tdir, jdir = tmp_path / "lme_traces", tmp_path / "lme_judged"
    tdir.mkdir()
    jdir.mkdir()
    for ns, ok in (("tiered_on", True), ("sweep_vector_k_24", False)):
        (tdir / f"{ns}.jsonl").write_text(json.dumps(_trace("q1")) + "\n")
        (jdir / f"{ns}.jsonl").write_text(json.dumps(_judge("q1", "multi-session", ok)) + "\n")
    out = tmp_path / "report.json"
    rc = main([
        "summarize", "--artifact-dir", str(tmp_path), "--arms", "vector_k_24",
        "--out", str(out), "--git-sha", "deadbeef",
        "--answer-model", "answer/m", "--judge-model", "judge/m", "--machine", "test box",
    ])
    assert rc == 0
    rep = json.loads(out.read_text())
    assert rep["git_sha"] == "deadbeef"
    assert rep["min_similarity"] == 0.58
    names = [a["arm"] for a in rep["arms"]]
    assert names == ["baseline", "vector_k_24"]
    assert rep["arms"][0]["accuracy"]["overall"] == 1.0
    assert rep["arms"][1]["accuracy"]["overall"] == 0.0
    assert rep["defaults_changed"] is False


def test_config_record_from_cfg_reads_the_live_config_including_span_caps():
    cfg = _cfg()
    cfg.full_span_cap = 7
    cfg.pointer_cap = 3
    rec = config_record_from_cfg(cfg)
    assert rec["vector_k"] == 12 and rec["injection_cap"] == 1080
    assert rec["full_span_cap"] == 7 and rec["pointer_cap"] == 3
    restore = apply_arm(cfg, SWEEP_ARMS["cap_4000"])
    try:
        assert config_record_from_cfg(cfg)["injection_cap"] == 4000
    finally:
        restore()


def test_summary_reports_the_recorded_config_not_fresh_defaults():
    rec = SWEEP_ARMS["vector_k_24"].config_record(full_span_cap=9, pointer_cap=2)
    traces = [_trace("q1", arm_config=rec), _trace("q2", arm_config=rec)]
    out = build_arm_summary("vector_k_24", SWEEP_ARMS["vector_k_24"], traces, [],
                            full_span_cap=4, pointer_cap=15)
    assert out["config"]["full_span_cap"] == 9 and out["config"]["pointer_cap"] == 2
    assert out["config_source"] == "recorded in the traces"
    assert "config_consistent" not in out
    assert "config_differs_from_arm" not in out


def test_summary_flags_inconsistent_and_mismatched_recorded_configs():
    arm = SWEEP_ARMS["vector_k_24"]
    good = arm.config_record(full_span_cap=4, pointer_cap=15)
    other = dict(good, pointer_cap=5)
    out = build_arm_summary("vector_k_24", arm, [_trace("q1", arm_config=good),
                            _trace("q2", arm_config=other)], [], full_span_cap=4, pointer_cap=15)
    assert out["config_consistent"] is False
    assert len(out["config_variants"]) == 2
    wrong = dict(good, vector_k=48)
    out2 = build_arm_summary("vector_k_24", arm, [_trace("q1", arm_config=wrong)], [],
                             full_span_cap=4, pointer_cap=15)
    assert out2["config_differs_from_arm"] == ["vector_k"]


def test_summary_without_recorded_config_says_intended():
    out = build_arm_summary("hybrid", SWEEP_ARMS["hybrid"], [_trace("q1")], [],
                            full_span_cap=4, pointer_cap=15)
    assert out["config_source"].startswith("intended")


def test_cpu_namespace_and_skip_filename():
    assert cpu_namespace("sweep_hybrid") == "sweep_hybrid__cpu"
    assert skip_filename("sweep_hybrid__cpu") == "sweep_skip_sweep_hybrid__cpu.json"


def test_summarize_cpu_only_reads_only_the_cpu_namespaces(tmp_path):
    tdir, jdir = tmp_path / "lme_traces", tmp_path / "lme_judged"
    tdir.mkdir()
    jdir.mkdir()
    # GPU run says correct, CPU run says wrong; --cpu-only must report the CPU one.
    for ns, ok in (("tiered_on", True), ("tiered_on__cpu", False),
                   ("sweep_hybrid", True), ("sweep_hybrid__cpu", False)):
        (tdir / f"{ns}.jsonl").write_text(json.dumps(_trace("q1")) + "\n")
        (jdir / f"{ns}.jsonl").write_text(json.dumps(_judge("q1", "multi-session", ok)) + "\n")
    out = tmp_path / "cpu.json"
    assert main(["summarize", "--artifact-dir", str(tmp_path), "--arms", "hybrid",
                 "--out", str(out), "--cpu-only"]) == 0
    rep = json.loads(out.read_text())
    assert rep["cpu_only"] is True
    assert [a["accuracy"]["overall"] for a in rep["arms"]] == [0.0, 0.0]
    assert [a["namespace"] for a in rep["arms"]] == ["tiered_on__cpu", "sweep_hybrid__cpu"]


def test_summarize_reports_a_skipped_hybrid_arm_from_its_skip_file(tmp_path):
    (tmp_path / "committed").mkdir()
    (tmp_path / "committed" / skip_filename("sweep_hybrid")).write_text(
        json.dumps({"arm": "hybrid", "reason": "skipped: 0 claims rows", "claim_rows": 0})
    )
    out = tmp_path / "r.json"
    assert main(["summarize", "--artifact-dir", str(tmp_path), "--arms", "hybrid",
                 "--out", str(out)]) == 0
    rep = json.loads(out.read_text())
    assert rep["arms"][-1] == {"arm": "hybrid", "namespace": "sweep_hybrid",
                               "skipped": "skipped: 0 claims rows", "claim_rows": 0}


def test_quantity_aggregate_arm_turns_on_only_the_sprint4_flag():
    cfg = _cfg()
    apply_arm(cfg, SWEEP_ARMS["quantity_aggregate"])
    assert cfg.quantity_aggregate is True
    assert (cfg.vector_k, cfg.retrieval_mode, cfg.tiered_injection, cfg.min_similarity) == (12, "vector", True, 0.58)
    other = _cfg()
    apply_arm(other, SWEEP_ARMS["vector_k_48"])
    assert other.quantity_aggregate is False
    assert config_record_from_cfg(cfg)["quantity_aggregate"] is True


def test_restrict_to_qids_keeps_order_and_only_listed_ids(tmp_path):
    from scripts.eval_sweep_arms import restrict_to_qids
    f = tmp_path / "qids.txt"
    f.write_text("q3\n\nq1\n# comment\nzz\n")
    assert restrict_to_qids(["q1", "q2", "q3"], f) == ["q1", "q3"]
    assert restrict_to_qids(["q1", "q2"], None) == ["q1", "q2"]



def test_quantity_aggregate_4b_arm_enables_the_candidate_routes_only():
    cfg = _cfg()
    apply_arm(cfg, SWEEP_ARMS["quantity_aggregate_4b"])
    assert cfg.quantity_aggregate is True
    assert tuple(cfg.quantity_aggregate_routes) == ("date_diff", "count", "sum_money", "sum_duration")
    assert (cfg.vector_k, cfg.retrieval_mode, cfg.tiered_injection, cfg.min_similarity) == (12, "vector", True, 0.58)
    assert config_record_from_cfg(cfg)["quantity_aggregate_routes"] == ["date_diff", "count", "sum_money",
                                                                        "sum_duration"]
    plain = _cfg()
    apply_arm(plain, SWEEP_ARMS["quantity_aggregate"])
    assert tuple(plain.quantity_aggregate_routes) == ("date_diff",)

