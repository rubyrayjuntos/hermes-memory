"""Empty answer-model replies, and a selectable judge model, in the 500-run harness.

No network: the HTTP call is stubbed. No dataset text, no database.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "docs/evals/longmemeval/500_run/scripts"
DEFAULT_JUDGE = "openai/gpt-4o-2024-08-06"
MINI_JUDGE = "openai/gpt-4o-mini"


def _load(name, monkeypatch, tmp_path):
    monkeypatch.setenv("LME_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    data = tmp_path / "longmemeval_s_cleaned.json"
    if not data.exists():
        data.write_text(json.dumps([]))
    monkeypatch.setenv("LME_DATASET_PATH", str(data))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    sys.modules.pop("lme_paths", None)
    sys.modules.pop("lme_openrouter_client", None)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def client(monkeypatch, tmp_path):
    mod = _load("lme_openrouter_client", monkeypatch, tmp_path)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    yield mod
    sys.modules.pop("lme_paths", None)
    sys.modules.pop("lme_openrouter_client", None)


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def json(self):
        return self._payload


def _payload(content, cost=0.001):
    return {
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 0, "cost": cost},
        "model": "m",
    }


def _stub_post(client, monkeypatch, payloads):
    calls = []

    def post(*_a, **_k):
        calls.append(1)
        return _Resp(payloads[min(len(calls) - 1, len(payloads) - 1)])

    monkeypatch.setattr(client.requests, "post", post)
    return calls


def test_normal_reply_is_unchanged(client, monkeypatch):
    calls = _stub_post(client, monkeypatch, [_payload("  an answer  ")])
    out = client.call_openrouter("m", "p", 10)
    assert out["content"] == "an answer"
    assert out["empty_reply"] is False
    assert out["attempts"] == 1
    assert len(calls) == 1


@pytest.mark.parametrize("content", [None, "", "   "])
def test_empty_reply_retries_a_bounded_number_then_returns_a_marked_result(client, monkeypatch, content):
    calls = _stub_post(client, monkeypatch, [_payload(content)])
    out = client.call_openrouter("m", "p", 10, retries=3)
    assert len(calls) == 3
    assert out["content"] == ""
    assert out["empty_reply"] is True
    assert out["attempts"] == 3
    assert out["cost"] == pytest.approx(0.003)  # every attempt's reported cost is kept


def test_reply_after_one_empty_attempt_succeeds(client, monkeypatch):
    calls = _stub_post(client, monkeypatch, [_payload(None), _payload("ok")])
    out = client.call_openrouter("m", "p", 10, retries=5)
    assert out["content"] == "ok" and out["empty_reply"] is False
    assert out["attempts"] == 2 and len(calls) == 2


def test_missing_choices_counts_as_empty_not_a_crash(client, monkeypatch):
    _stub_post(client, monkeypatch, [{"usage": {"prompt_tokens": 5}}])
    out = client.call_openrouter("m", "p", 10, retries=2)
    assert out["empty_reply"] is True and out["content"] == ""


def test_http_errors_still_raise_after_retries(client, monkeypatch):
    def post(*_a, **_k):
        return _Resp({}, status=500)

    monkeypatch.setattr(client.requests, "post", post)
    with pytest.raises(RuntimeError, match="failed after"):
        client.call_openrouter("m", "p", 10, retries=2)


def test_failed_answer_fields_mark_the_row():
    from scripts.eval_sweep_arms import answer_failure_fields

    assert answer_failure_fields({"empty_reply": False}) == {}
    fields = answer_failure_fields({"empty_reply": True, "attempts": 5})
    assert fields == {"answer_failed": True, "answer_error": "empty_reply_after_5_attempts"}


def test_judge_model_flag_beats_env_and_default():
    from scripts.eval_sweep_arms import DEFAULT_JUDGE_MODEL, resolve_judge_model

    assert DEFAULT_JUDGE_MODEL == DEFAULT_JUDGE
    assert resolve_judge_model(None, {}) == DEFAULT_JUDGE
    assert resolve_judge_model(None, {"LME_JUDGE_MODEL": MINI_JUDGE}) == MINI_JUDGE
    assert resolve_judge_model("x/y", {"LME_JUDGE_MODEL": MINI_JUDGE}) == "x/y"


def test_judge_output_namespace_separates_non_default_judges():
    from scripts.eval_sweep_arms import judge_output_namespace

    assert judge_output_namespace("tiered_on", DEFAULT_JUDGE) == "tiered_on"
    assert judge_output_namespace("sweep_hybrid", DEFAULT_JUDGE) == "sweep_hybrid"
    assert judge_output_namespace("sweep_hybrid", MINI_JUDGE) == "sweep_hybrid__judge-gpt-4o-mini"
    assert judge_output_namespace("tiered_on__cpu", MINI_JUDGE) == "tiered_on__cpu__judge-gpt-4o-mini"


def test_summarize_failed_answers_count_as_wrong_and_are_reported():
    from scripts.eval_sweep_arms import SWEEP_ARMS, build_arm_summary

    traces = [
        {"question_id": "q1", "hypothesis": "a"},
        {"question_id": "q2", "hypothesis": "", "answer_failed": True,
         "answer_error": "empty_reply_after_5_attempts"},
    ]
    judged = [
        {"question_id": "q1", "question_type": "multi-session", "label_correct": True},
        {"question_id": "q2", "question_type": "multi-session", "label_correct": True},
    ]
    out = build_arm_summary("hybrid", SWEEP_ARMS["hybrid"], traces, judged,
                            full_span_cap=4, pointer_cap=15)
    assert out["answer_failed"] == 1
    assert out["accuracy"]["overall"] == 0.5  # the failed answer is wrong even if a judge said yes
    assert out["accuracy"]["by_question_type"]["multi-session"]["correct"] == 1


def test_summarize_reports_judge_models_seen_in_the_rows():
    from scripts.eval_sweep_arms import SWEEP_ARMS, build_arm_summary

    judged = [
        {"question_id": "q1", "question_type": "t", "label_correct": True, "judge_model": MINI_JUDGE},
    ]
    out = build_arm_summary("hybrid", SWEEP_ARMS["hybrid"], [{"question_id": "q1"}], judged,
                            full_span_cap=4, pointer_cap=15)
    assert out["judge_models"] == [MINI_JUDGE]


def test_summarize_selects_the_judge_file_for_the_judge_model(tmp_path):
    from scripts.eval_sweep_arms import main

    tdir, jdir = tmp_path / "lme_traces", tmp_path / "lme_judged"
    tdir.mkdir()
    jdir.mkdir()
    (tdir / "tiered_on.jsonl").write_text(json.dumps({"question_id": "q1"}) + "\n")
    (jdir / "tiered_on.jsonl").write_text(json.dumps(
        {"question_id": "q1", "question_type": "t", "label_correct": True,
         "judge_model": DEFAULT_JUDGE}) + "\n")
    (jdir / "tiered_on__judge-gpt-4o-mini.jsonl").write_text(json.dumps(
        {"question_id": "q1", "question_type": "t", "label_correct": False,
         "judge_model": MINI_JUDGE}) + "\n")
    out = tmp_path / "r.json"
    assert main(["summarize", "--artifact-dir", str(tmp_path), "--arms", "hybrid",
                 "--judge-file-model", MINI_JUDGE, "--out", str(out)]) == 0
    rep = json.loads(out.read_text())
    base = rep["arms"][0]
    assert base["arm"] == "baseline"
    # The baseline row keeps the official judge's file unless --baseline-judge-file-model says otherwise.
    assert base["accuracy"]["overall"] == 1.0
    assert base["judge_file"] == "tiered_on.jsonl"


def test_judge_cli_accepts_judge_model_flag(monkeypatch, tmp_path):
    judge = _load("lme_judge", monkeypatch, tmp_path)
    args = judge.parse_args(["--condition", "tiered_on", "--judge-model", MINI_JUDGE])
    assert args.judge_model == MINI_JUDGE
    args = judge.parse_args(["--condition", "tiered_on"])
    assert args.judge_model is None


def test_summarize_can_use_different_judges_for_baseline_and_arms(tmp_path):
    from scripts.eval_sweep_arms import main

    tdir, jdir = tmp_path / "lme_traces", tmp_path / "lme_judged"
    tdir.mkdir()
    jdir.mkdir()
    for ns in ("tiered_on", "sweep_hybrid"):
        (tdir / f"{ns}.jsonl").write_text(json.dumps({"question_id": "q1"}) + "\n")
    (jdir / "tiered_on.jsonl").write_text(json.dumps(
        {"question_id": "q1", "question_type": "t", "label_correct": True,
         "judge_model": DEFAULT_JUDGE}) + "\n")
    (jdir / "sweep_hybrid__judge-gpt-4o-mini.jsonl").write_text(json.dumps(
        {"question_id": "q1", "question_type": "t", "label_correct": False,
         "judge_model": MINI_JUDGE}) + "\n")
    out = tmp_path / "r.json"
    assert main(["summarize", "--artifact-dir", str(tmp_path), "--arms", "hybrid",
                 "--judge-file-model", MINI_JUDGE, "--out", str(out)]) == 0
    base, arm = json.loads(out.read_text())["arms"]
    assert base["judge_file"] == "tiered_on.jsonl" and base["accuracy"]["overall"] == 1.0
    assert arm["judge_file"] == "sweep_hybrid__judge-gpt-4o-mini.jsonl"
    assert arm["accuracy"]["overall"] == 0.0


def test_usage_is_summed_over_empty_attempts(client, monkeypatch):
    calls = _stub_post(client, monkeypatch, [_payload(None, cost=0.002), _payload("ok", cost=0.003)])
    out = client.call_openrouter("m", "p", 10)
    assert len(calls) == 2
    assert out["prompt_tokens"] == 200
    assert out["cost"] == pytest.approx(0.005)


def test_usage_is_summed_when_every_attempt_is_empty(client, monkeypatch):
    _stub_post(client, monkeypatch, [_payload(None, cost=0.002)])
    out = client.call_openrouter("m", "p", 10, retries=3)
    assert out["empty_reply"] is True
    assert out["prompt_tokens"] == 300
    assert out["cost"] == pytest.approx(0.006)


def test_single_normal_call_keeps_its_own_usage(client, monkeypatch):
    _stub_post(client, monkeypatch, [_payload("ok", cost=0.004)])
    out = client.call_openrouter("m", "p", 10)
    assert out["prompt_tokens"] == 100 and out["cost"] == pytest.approx(0.004)
