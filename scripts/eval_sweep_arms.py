#!/usr/bin/env python3
"""Sprint 3 fixed retrieval sweep arms (answer-only, one factor at a time).

This module holds the pieces that need no database, network or dataset: the
arm table, how an arm is applied to a config inside the harness process, and
the per-arm summary JSON. ``docs/evals/longmemeval/500_run/scripts`` calls it
(``lme_generate_tiered.py --arm``, ``lme_judge.py --arm``).

Source of the arm list: ROADMAP.md item 3 and
docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md §3.3.
Baseline is ``tiered_on`` (code default after G8): ``vector_k`` 12, injection
cap 1080, ``retrieval_mode`` vector, ``min_similarity`` 0.58. ``tiered_off`` is
the existing condition and is the tiered one-factor arm; it is not repeated
here. Nothing in this module changes a default in ``src/``.

Not in this arm table, on purpose:

* ``min_similarity`` 0.55: ROADMAP says it can be a later labelled arm.
* neighbors none / same-session quantity rows: ROADMAP's fixed arms do not name
  them, and the quantity arm needs the typed-fact table.
* the lexical arm in the combined arm: the lexical spec has not landed.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from scripts.eval_answer_only import (
    NOT_MEASURED,
    reject_reuse_dsn,
    write_harness_json,
)

BASELINE_VECTOR_K = 12
BASELINE_CAP = 1080  # int(min(1200, 1200) * 0.90)
BASELINE_MIN_SIMILARITY = 0.58

# Existing conditions that sit beside the arms in the report:
# trace namespace -> label in the report.
BASELINE_NAMESPACES = {"tiered_on": "baseline", "tiered_off": "tiered_off"}

# Dry-run figures, docs/evals/longmemeval/dryrun_20q_final_report.json:
# cost.total_usd_estimated 0.43 for 20 questions, projected_full_500_usd 10.75.
DRYRUN_USD_PER_QUESTION = 0.43 / 20
# Spec §1 retrieval-widening: ~1,390 prompt tokens per question at the 1080 cap.
BASELINE_PROMPT_TOKENS = 1390
COST_BASIS = (
    "estimate from docs/evals/longmemeval/dryrun_20q_final_report.json "
    "(cost.total_usd_estimated 0.43 per 20 questions; projected_full_500_usd 10.75). "
    "high_usd scales that whole per-question figure by prompt tokens "
    "(1390 - 1080 + cap) / 1390 and is an upper bound"
)

ANSWER_CAP_USD_DEFAULT = 15.0
JUDGE_CAP_USD_DEFAULT = 3.0


@dataclass(frozen=True)
class Arm:
    name: str
    description: str
    vector_k: int = BASELINE_VECTOR_K
    injection_cap: int = BASELINE_CAP
    retrieval_mode: str = "vector"
    tiered_injection: bool = True
    min_similarity: float = BASELINE_MIN_SIMILARITY
    requires_claims: bool = False
    quantity_aggregate: bool = False
    # None keeps the config default (date_diff only); Sprint 4b's judged arm names its routes.
    quantity_aggregate_routes: tuple[str, ...] | None = None

    @property
    def namespace(self) -> str:
        return arm_namespace(self.name)

    def config_record(self, *, full_span_cap: int, pointer_cap: int) -> dict:
        return {
            "vector_k": self.vector_k,
            "injection_cap": self.injection_cap,
            "retrieval_mode": self.retrieval_mode,
            "tiered_injection": self.tiered_injection,
            "min_similarity": self.min_similarity,
            "full_span_cap": full_span_cap,
            "pointer_cap": pointer_cap,
            "neighbors": "+-1 (unchanged)",
            "lexical_arm": False,
            "quantity_aggregate": self.quantity_aggregate,
            "quantity_aggregate_routes": list(self.quantity_aggregate_routes or _default_routes()),
        }


def _default_routes() -> tuple[str, ...]:
    from hermes_memory.config import HybridAgeConfig

    return tuple(HybridAgeConfig().quantity_aggregate_routes)


BASELINE_ARM = Arm("baseline", "tiered_on, vector, k=12, cap 1080, min_similarity 0.58")
TIERED_OFF_ARM = Arm(
    "tiered_off", "baseline with tiered_injection false (existing condition)",
    tiered_injection=False,
)

SWEEP_ARMS: dict[str, Arm] = {
    arm.name: arm
    for arm in (
        Arm("vector_k_24", "vector_k 24, everything else baseline", vector_k=24),
        Arm("vector_k_48", "vector_k 48, everything else baseline", vector_k=48),
        Arm("cap_2000", "injection cap 2000, everything else baseline", injection_cap=2000),
        Arm("cap_4000", "injection cap 4000, everything else baseline", injection_cap=4000),
        Arm(
            "hybrid",
            "retrieval_mode hybrid (claim ANN, linking, two-hop walk; no LLM)",
            retrieval_mode="hybrid",
            requires_claims=True,
        ),
        Arm(
            "combined_k48",
            "vector_k 48 inside the 1080 cap, tiered on, neighbors +-1, hybrid off",
            vector_k=48,
        ),
        Arm(
            "quantity_aggregate",
            "Sprint 4 quantity_aggregate on (typed quantity rows + SQL aggregate line), everything else "
            "baseline; needs the rules quantity backfill on the eval database first",
            quantity_aggregate=True,
        ),
        Arm(
            "quantity_aggregate_4b",
            "Sprint 4b: quantity_aggregate on with routes date_diff, count, sum_money, sum_duration (rules v2 "
            "precision pass); needs the v2 rules quantity backfill on the eval database first",
            quantity_aggregate=True,
            quantity_aggregate_routes=("date_diff", "count", "sum_money", "sum_duration"),
        ),
    )
}
ARM_ORDER = list(SWEEP_ARMS)


DEFAULT_JUDGE_MODEL = "openai/gpt-4o-2024-08-06"  # official LongMemEval judge; headline baseline
SWEEP_JUDGE_MODEL = "openai/gpt-4o-mini"  # cheaper judge for the sweep arms only
JUDGE_MODEL_ENV = "LME_JUDGE_MODEL"


def resolve_judge_model(flag: str | None, env) -> str:
    """--judge-model, else LME_JUDGE_MODEL, else the official gpt-4o judge."""
    if flag and str(flag).strip():
        return str(flag).strip()
    from_env = str(env.get(JUDGE_MODEL_ENV) or "").strip()
    return from_env or DEFAULT_JUDGE_MODEL


def judge_model_slug(model: str) -> str:
    tail = model.split("/", 1)[1] if "/" in model else model
    return re.sub(r"[^a-z0-9]+", "-", tail.lower()).strip("-")


def judge_output_namespace(namespace: str, model: str) -> str:
    """Judged-file namespace. The default judge keeps the old file name; any other
    judge gets ``__judge-<slug>`` so skip-if-done and the summary never mix judges."""
    if model == DEFAULT_JUDGE_MODEL:
        return namespace
    return f"{namespace}__judge-{judge_model_slug(model)}"


def answer_failure_fields(result: dict) -> dict:
    """Trace-row fields for an answer call that came back empty on every attempt."""
    if not result.get("empty_reply"):
        return {}
    attempts = result.get("attempts", NOT_MEASURED)
    return {"answer_failed": True, "answer_error": f"empty_reply_after_{attempts}_attempts"}


def arm_namespace(name: str) -> str:
    return f"sweep_{name}"


def cpu_namespace(namespace: str) -> str:
    """The CPU-only run of any namespace (same rule as ``completion_namespace``)."""
    return f"{namespace}__cpu"


def skip_filename(namespace: str) -> str:
    return f"sweep_skip_{namespace}.json"


def config_record_from_cfg(cfg, tokens_module=None) -> dict:
    """The configuration a run actually used, read from the live config.

    Called after the baseline, the arm and the tiered flag are all applied (and
    after any cap install), so the record is what ``prefetch`` saw.
    """
    tok = tokens_module or _tokens_module()
    return {
        "vector_k": int(cfg.vector_k),
        "injection_cap": int(tok.injection_token_cap(cfg.max_tokens)),
        "retrieval_mode": str(cfg.retrieval_mode),
        "tiered_injection": bool(cfg.tiered_injection),
        "min_similarity": float(cfg.min_similarity),
        "full_span_cap": int(cfg.full_span_cap),
        "pointer_cap": int(cfg.pointer_cap),
        "neighbors": "+-1 (unchanged)",
        "lexical_arm": False,
        "quantity_aggregate": bool(getattr(cfg, "quantity_aggregate", False)),
        "quantity_aggregate_routes": list(getattr(cfg, "quantity_aggregate_routes", _default_routes())),
    }


def _tokens_module():
    from hermes_memory import tokens

    return tokens


def max_tokens_for_cap(cap: int, tokens_module=None) -> int:
    """Smallest ``max_tokens`` whose injection cap is exactly ``cap``."""
    tok = tokens_module or _tokens_module()
    mt = max(1, int(math.ceil(cap / 0.90)) - 2)
    while tok.injection_token_cap(mt, hard_cap=10**9) < cap:
        mt += 1
    if tok.injection_token_cap(mt, hard_cap=10**9) != cap:
        raise ValueError(f"no max_tokens gives an injection cap of exactly {cap}")
    return mt


def install_injection_cap(tokens_module, cap: int):
    """Raise ``INJECTION_HARD_CAP`` inside this process; return a restore callable.

    ``injection_token_cap`` binds its ``hard_cap`` default when the function is
    defined, so the module constant alone is not enough. The installed default
    in ``src/`` stays 1200/1080.
    """
    mt = max_tokens_for_cap(cap, tokens_module)
    fn = tokens_module.injection_token_cap
    old_hard = tokens_module.INJECTION_HARD_CAP
    old_defaults = fn.__defaults__
    tokens_module.INJECTION_HARD_CAP = mt
    fn.__defaults__ = (mt,)

    def restore() -> None:
        tokens_module.INJECTION_HARD_CAP = old_hard
        fn.__defaults__ = old_defaults

    return restore


def restrict_to_qids(remaining, qids_file):
    """Keep only the question ids listed in qids_file (one per line; blank and # lines skipped).

    Used to answer and judge only the questions whose injection an arm changed. The file holds
    benchmark question ids only, no text.
    """
    if qids_file is None:
        return list(remaining)
    wanted = {ln.strip() for ln in Path(qids_file).read_text().splitlines()
              if ln.strip() and not ln.strip().startswith("#")}
    return [q for q in remaining if q in wanted]


def apply_arm(cfg, arm: Arm):
    """Apply one arm on top of ``apply_baseline(cfg)``. Returns a restore callable."""
    tok = _tokens_module()
    cfg.vector_k = arm.vector_k
    cfg.retrieval_mode = arm.retrieval_mode
    cfg.tiered_injection = arm.tiered_injection
    cfg.min_similarity = arm.min_similarity
    cfg.quantity_aggregate = arm.quantity_aggregate
    cfg.quantity_aggregate_routes = tuple(arm.quantity_aggregate_routes or _default_routes())
    cfg.max_tokens = max_tokens_for_cap(arm.injection_cap, tok)
    if cfg.max_tokens > tok.INJECTION_HARD_CAP:
        return install_injection_cap(tok, arm.injection_cap)
    return lambda: None


_SPAN_OR_SPANS = re.compile(r'<span[^>]*\bid="(\d+)"|\bspans="([\d,]*)"')


def extract_injected_turn_ids(text: str) -> list[int]:
    """Turn ids named in an injected block: ``<span id>`` and hybrid ``spans=``."""
    seen: list[int] = []
    for span_id, span_list in _SPAN_OR_SPANS.findall(text or ""):
        ids = [span_id] if span_id else [p for p in span_list.split(",") if p]
        for raw in ids:
            value = int(raw)
            if value not in seen:
                seen.append(value)
    return seen


def claims_gate(claim_rows: int) -> str | None:
    """Reason to skip the hybrid arm, or None. Spec §3.3: legal only with claims."""
    if claim_rows <= 0:
        return "skipped: the eval database has 0 claims rows, so hybrid retrieval has nothing to walk"
    return None


def percentile(values, q: float):
    """Nearest-rank percentile. ``not measured yet`` for an empty list."""
    vals = sorted(float(v) for v in values)
    if not vals:
        return NOT_MEASURED
    rank = max(1, math.ceil(q / 100.0 * len(vals)))
    return vals[min(rank, len(vals)) - 1]


def estimate_arm_cost(arm: Arm, *, questions: int = 500) -> dict:
    """Labelled estimate (answer plus judge) from the 20-question dry run."""
    base = DRYRUN_USD_PER_QUESTION * questions
    factor = max(1.0, (BASELINE_PROMPT_TOKENS - BASELINE_CAP + arm.injection_cap) / BASELINE_PROMPT_TOKENS)
    return {
        "questions": questions,
        "low_usd": round(base, 4),
        "high_usd": round(base * factor, 4),
        "basis": COST_BASIS,
    }


def _is_num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _sum_numeric(rows, key):
    if not rows:
        return NOT_MEASURED
    vals = [r.get(key) for r in rows]
    if not all(_is_num(v) for v in vals):
        return NOT_MEASURED
    return sum(vals)


def _mean(vals):
    vals = [v for v in vals if _is_num(v)]
    return sum(vals) / len(vals) if vals else NOT_MEASURED


def build_arm_summary(
    name, arm: Arm, traces, judged, *, full_span_cap: int, pointer_cap: int, namespace: str | None = None
) -> dict:
    """Per-arm summary. Reads only ids, numbers and labels; never turn text."""
    intended = arm.config_record(full_span_cap=full_span_cap, pointer_cap=pointer_cap)
    recorded = []
    for row in traces:
        rec = row.get("arm_config")
        if isinstance(rec, dict) and rec not in recorded:
            recorded.append(rec)
    if not recorded:
        cfg, cfg_source = intended, "intended (the traces carry no recorded configuration)"
    else:
        cfg, cfg_source = dict(recorded[0]), "recorded in the traces"
    cfg_flags = {}
    if len(recorded) > 1:
        cfg_flags["config_consistent"] = False
        cfg_flags["config_variants"] = recorded
    if recorded:
        mismatch = sorted(
            k for k in ("vector_k", "injection_cap", "retrieval_mode", "tiered_injection", "min_similarity")
            if cfg.get(k) != intended.get(k)
        )
        if mismatch:
            cfg_flags["config_differs_from_arm"] = mismatch
    claim_rows = next((r["claim_rows"] for r in traces if _is_num(r.get("claim_rows"))), None)
    if claim_rows is not None:
        cfg["claim_rows"] = claim_rows
    gold = [r["evidence_session_recall"] for r in traces if _is_num(r.get("evidence_session_recall"))]
    all_in = sum(1 for v in gold if v >= 1.0 - 1e-9)
    spans = [
        r["spans_injected"] if _is_num(r.get("spans_injected")) else len(r.get("injected_turn_ids") or [])
        for r in traces
    ]
    # An answer that came back empty on every attempt is a failed answer: it is
    # scored wrong whatever a judge wrote, and it is counted in ``answer_failed``.
    failed_ids = {r.get("question_id") for r in traces if r.get("answer_failed")}

    def _correct(row) -> bool:
        return bool(row.get("label_correct")) and row.get("question_id") not in failed_ids

    judged_ids = {r.get("question_id") for r in judged}
    unjudged_failed = [
        {"question_id": r.get("question_id"), "question_type": r.get("question_type") or "unknown",
         "label_correct": False}
        for r in traces
        if r.get("answer_failed") and r.get("question_id") not in judged_ids
    ]
    scored = list(judged) + unjudged_failed
    by_type: dict[str, dict] = {}
    for row in scored:
        slot = by_type.setdefault(row.get("question_type") or "unknown", {"n": 0, "correct": 0})
        slot["n"] += 1
        slot["correct"] += 1 if _correct(row) else 0
    for slot in by_type.values():
        slot["accuracy"] = slot["correct"] / slot["n"]
    correct = sum(1 for r in scored if _correct(r))
    judge_models = sorted({str(r["judge_model"]) for r in judged if r.get("judge_model")})
    latencies = [r["lookup_latency_s"] for r in traces if _is_num(r.get("lookup_latency_s"))]
    return {
        "arm": name,
        "description": arm.description,
        "namespace": namespace or (arm.namespace if name in SWEEP_ARMS else name),
        "config": cfg,
        "config_source": cfg_source,
        **cfg_flags,
        "questions_run": len(traces),
        "questions_judged": len(judged),
        "answer_failed": len(failed_ids),
        "judge_models": judge_models,
        "complete": bool(traces) and len(judged) == len(traces),
        "answer_tokens": {
            "in": _sum_numeric(traces, "prompt_tokens"),
            "out": _sum_numeric(traces, "completion_tokens"),
        },
        "judge_tokens": {
            "in": _sum_numeric(judged, "prompt_tokens"),
            "out": _sum_numeric(judged, "completion_tokens"),
        },
        "answer_cost_usd": _sum_numeric(traces, "cost_usd"),
        "judge_cost_usd": _sum_numeric(judged, "cost_usd"),
        "prefetch_latency_s": {
            "p50": percentile(latencies, 50),
            "p95": percentile(latencies, 95),
        },
        "embed_latency_s": NOT_MEASURED,
        "retrieval_completeness": {
            "questions_with_gold_sessions": len(gold),
            "gold_sessions_all_injected": all_in if gold else NOT_MEASURED,
            "gold_session_coverage": (all_in / len(gold)) if gold else NOT_MEASURED,
            "mean_session_recall": _mean(gold),
            "mean_turn_recall": _mean([r.get("evidence_turn_recall") for r in traces]),
        },
        "injected": {
            "mean_spans": _mean(spans) if traces else NOT_MEASURED,
            "mean_sessions": _mean([r.get("sessions_injected") for r in traces]),
            "mean_tokens_est": _mean([r.get("injected_tokens_est") for r in traces]),
        },
        "accuracy": {
            "overall": (correct / len(scored)) if scored else NOT_MEASURED,
            "by_question_type": by_type,
        },
        "model_calls_at_extraction": 0,
    }


def build_sweep_report(*, arms, meta: dict) -> dict:
    return {
        "report": "sprint3_fixed_retrieval_sweeps",
        "git_sha": meta.get("git_sha", NOT_MEASURED),
        "answer_model": meta.get("answer_model", NOT_MEASURED),
        "judge_model": meta.get("judge_model", NOT_MEASURED),
        "machine": meta.get("machine", NOT_MEASURED),
        "min_similarity": BASELINE_MIN_SIMILARITY,
        "defaults_changed": False,
        "note": (
            "One factor at a time from the tiered_on baseline. A winning arm is a "
            "recommendation for Ray; no default in src/ is changed by this report."
        ),
        "cpu_only": bool(meta.get("cpu_only", False)),
        "arms": list(arms),
    }


def _load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _skip_entry(artifact_dir: Path, namespace: str):
    path = artifact_dir / "committed" / skip_filename(namespace)
    if path.is_file():
        return json.loads(path.read_text())
    return None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    plan = sub.add_parser("plan", help="print the arm list and cost estimates; no connection")
    plan.add_argument("--questions", type=int, default=500)
    summ = sub.add_parser("summarize", help="build the per-arm report JSON from trace files")
    summ.add_argument("--artifact-dir", required=True)
    summ.add_argument("--arms", nargs="*", choices=ARM_ORDER, default=ARM_ORDER)
    summ.add_argument("--out", required=True)
    summ.add_argument("--cpu-only", action="store_true",
                      help="summarize the __cpu namespaces written by --cpu-only runs")
    summ.add_argument("--git-sha", default=NOT_MEASURED)
    summ.add_argument("--answer-model", default=NOT_MEASURED)
    summ.add_argument("--judge-model", default=NOT_MEASURED)
    summ.add_argument("--judge-file-model", default=None,
                      help="read the sweep arms' judged files written by this judge model (a "
                           "non-default judge writes <namespace>__judge-<slug>.jsonl). "
                           "Default: the official judge's files")
    summ.add_argument("--baseline-judge-file-model", default=None,
                      help="same, for the baseline / tiered_off rows only. Default: the "
                           "official judge's files, so a sweep judged by a cheap judge can sit "
                           "beside the gpt-4o baseline")
    summ.add_argument("--machine", default=NOT_MEASURED)
    return parser


def _span_caps() -> tuple[int, int]:
    from hermes_memory.config import HybridAgeConfig

    cfg = HybridAgeConfig()
    return int(cfg.full_span_cap), int(cfg.pointer_cap)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    reject_reuse_dsn(argv)
    args = _parser().parse_args(argv)
    if args.cmd == "plan":
        out = {
            "min_similarity": BASELINE_MIN_SIMILARITY,
            "baseline_namespaces": BASELINE_NAMESPACES,
            "arms": [
                {
                    "arm": arm.name,
                    "namespace": arm.namespace,
                    "description": arm.description,
                    "config": arm.config_record(full_span_cap=_span_caps()[0], pointer_cap=_span_caps()[1]),
                    "estimate_usd": estimate_arm_cost(arm, questions=args.questions),
                }
                for arm in SWEEP_ARMS.values()
            ],
        }
        print(json.dumps(out, indent=2))
        return 0
    root = Path(args.artifact_dir)
    trace_dir, judge_dir = root / "lme_traces", root / "lme_judged"
    full_cap, ptr_cap = _span_caps()
    summaries = []
    arm_judge_model = args.judge_file_model or DEFAULT_JUDGE_MODEL
    baseline_judge_model = args.baseline_judge_file_model or DEFAULT_JUDGE_MODEL

    def judged_name(ns: str, model: str) -> str:
        return f"{judge_output_namespace(ns, model)}.jsonl"

    def read_judged(ns: str, model: str) -> list[dict]:
        return _load_jsonl(judge_dir / judged_name(ns, model))

    def ns_of(base: str) -> str:
        return cpu_namespace(base) if args.cpu_only else base

    for base_ns, label in BASELINE_NAMESPACES.items():
        ns = ns_of(base_ns)
        if base_ns != "tiered_on" and not (trace_dir / f"{ns}.jsonl").is_file():
            continue
        arm = BASELINE_ARM if base_ns == "tiered_on" else TIERED_OFF_ARM
        summaries.append(build_arm_summary(
            label, arm, _load_jsonl(trace_dir / f"{ns}.jsonl"),
            read_judged(ns, baseline_judge_model),
            full_span_cap=full_cap, pointer_cap=ptr_cap, namespace=ns,
        ))
    for name in args.arms:
        arm = SWEEP_ARMS[name]
        ns = ns_of(arm.namespace)
        skip = _skip_entry(root, ns)
        if skip and not (trace_dir / f"{ns}.jsonl").is_file():
            summaries.append({"arm": name, "namespace": ns,
                              "skipped": skip.get("reason", "skipped"),
                              "claim_rows": skip.get("claim_rows", NOT_MEASURED)})
            continue
        summaries.append(build_arm_summary(
            name, arm, _load_jsonl(trace_dir / f"{ns}.jsonl"),
            read_judged(ns, arm_judge_model),
            full_span_cap=full_cap, pointer_cap=ptr_cap, namespace=ns,
        ))
    baseline_labels = set(BASELINE_NAMESPACES.values())
    for entry in summaries:
        if "namespace" in entry and "skipped" not in entry:
            model = baseline_judge_model if entry["arm"] in baseline_labels else arm_judge_model
            entry["judge_file"] = judged_name(entry["namespace"], model)
    report = build_sweep_report(arms=summaries, meta={
        "git_sha": args.git_sha, "answer_model": args.answer_model,
        "judge_model": args.judge_model, "machine": args.machine,
        "cpu_only": bool(args.cpu_only),
    })
    write_harness_json(report, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
