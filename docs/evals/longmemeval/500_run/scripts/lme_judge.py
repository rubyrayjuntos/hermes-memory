"""Judge grading: the OFFICIAL LongMemEval judge prompt from
src/evaluation/evaluate_qa.py (commit 9e0b455f, sha256
ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251),
reimplemented verbatim here (get_anscheck_prompt, copy-pasted unchanged)
so it can be routed through OpenRouter instead of a direct OpenAI client.
The prompt TEXT and grading LOGIC are byte-for-byte the official script's;
only the HTTP client/model routing differs.

judge_model = openai/gpt-4o-2024-08-06 via OpenRouter (same model id as
model_zoo['gpt-4o'] in the official script).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import lme_paths

lme_paths.ensure_import_paths()
if str(lme_paths.REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(lme_paths.REPO_ROOT))

from lme_openrouter_client import (  # noqa: E402
    Ledger,
    SpendCapHit,
    call_openrouter,
    estimate_judge_usd,
)
from scripts.eval_answer_only import NOT_MEASURED, reported_cost  # noqa: E402
from scripts.eval_rerun import (  # noqa: E402
    ResourceSampler,
    completion_namespace,
    wrap_phase,
    write_committed,
)
from scripts.eval_sweep_arms import (  # noqa: E402
    ARM_ORDER,
    JUDGE_CAP_USD_DEFAULT,
    arm_namespace,
    judge_output_namespace,
    resolve_judge_model,
)

DATASET_PATH = lme_paths.dataset_path()
TRACE_DIR = lme_paths.TRACE_DIR
JUDGE_DIR = lme_paths.JUDGE_DIR
JUDGE_DIR.mkdir(parents=True, exist_ok=True)


def get_anscheck_prompt(task, question, answer, response, abstention=False):
    """Verbatim copy of evaluate_qa.py's get_anscheck_prompt -- do not edit
    without re-diffing against the LongMemEval repo at 9e0b455f."""
    if not abstention:
        if task in ['single-session-user', 'single-session-assistant', 'multi-session']:
            template = "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response is equivalent to the correct answer or contains all the intermediate steps to get the correct answer, you should also answer yes. If the response only contains a subset of the information required by the answer, answer no. \n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
            prompt = template.format(question, answer, response)
        elif task == 'temporal-reasoning':
            template = "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response is equivalent to the correct answer or contains all the intermediate steps to get the correct answer, you should also answer yes. If the response only contains a subset of the information required by the answer, answer no. In addition, do not penalize off-by-one errors for the number of days. If the question asks for the number of days/weeks/months, etc., and the model makes off-by-one errors (e.g., predicting 19 days when the answer is 18), the model's response is still correct. \n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
            prompt = template.format(question, answer, response)
        elif task == 'knowledge-update':
            template = "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response contains some previous information along with an updated answer, the response should be considered as correct as long as the updated answer is the required answer.\n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
            prompt = template.format(question, answer, response)
        elif task == 'single-session-preference':
            template = "I will give you a question, a rubric for desired personalized response, and a response from a model. Please answer yes if the response satisfies the desired response. Otherwise, answer no. The model does not need to reflect all the points in the rubric. The response is correct as long as it recalls and utilizes the user's personal information correctly.\n\nQuestion: {}\n\nRubric: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."
            prompt = template.format(question, answer, response)
        else:
            raise NotImplementedError
    else:
        template = "I will give you an unanswerable question, an explanation, and a response from a model. Please answer yes if the model correctly identifies the question as unanswerable. The model could say that the information is incomplete, or some other information is given but the asked information is not.\n\nQuestion: {}\n\nExplanation: {}\n\nModel Response: {}\n\nDoes the model correctly identify the question as unanswerable? Answer yes or no only."
        prompt = template.format(question, answer, response)
    return prompt


def _write_judgment(out_path: Path, row: dict, judgments: list, cond: str) -> None:
    judgments.append({
        "question_id": row["question_id"],
        "condition": cond,
        "question_type": row["question_type"],
        "label_correct": row["label_correct"],
        "cost_usd": row["cost_usd"],
    })
    with open(out_path, "a") as f:
        f.write(json.dumps(row) + "\n")


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def parse_args(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--condition",
                     choices=["no_memory", "full_context", "tiered_off", "tiered_on"])
    ap.add_argument("--arm", choices=ARM_ORDER,
                    help="Sprint 3 fixed sweep arm; use instead of --condition")
    ap.add_argument("--judge-cap-usd", type=float, default=JUDGE_CAP_USD_DEFAULT,
                    help="spend cap for this arm's own judge ledger (ignored for --condition)")
    ap.add_argument("--cpu-only", action="store_true")
    ap.add_argument("--judge-model", default=None,
                    help="OpenRouter judge model id. Default: LME_JUDGE_MODEL, else "
                         "openai/gpt-4o-2024-08-06 (official judge). Any other model writes "
                         "lme_judged/<namespace>__judge-<slug>.jsonl")
    return ap.parse_args(argv)


def main():
    args = parse_args()
    if bool(args.condition) == bool(args.arm):
        raise SystemExit("give exactly one of --condition or --arm")
    judge_model = resolve_judge_model(args.judge_model, os.environ)
    if args.arm:
        namespace = arm_namespace(args.arm)
        if args.cpu_only:
            namespace = f"{namespace}__cpu"
    else:
        namespace = completion_namespace(args.condition, cpu_only=args.cpu_only)

    judged_namespace = judge_output_namespace(namespace, judge_model)

    def _run() -> None:
        _judge(args, namespace, judged_namespace, judge_model)

    wrap_phase(
        "judge",
        _run,
        sampler=ResourceSampler(),
        machine=os.environ.get("LME_MACHINE"),
        cpu_only=args.cpu_only,
        log_path=lme_paths.ARTIFACT_DIR / "committed" / f"judge_resource_log_{judged_namespace}.json",
        env=os.environ,
    )


def _judge(args, namespace: str, judged_namespace: str, judge_model: str) -> None:

    dataset = json.load(open(DATASET_PATH))
    qid2q = {q["question_id"]: q for q in dataset}

    hyp_path = TRACE_DIR / f"{namespace}.jsonl"
    hypotheses = load_jsonl(hyp_path)
    out_path = JUDGE_DIR / f"{judged_namespace}.jsonl"
    print(f"judge model: {judge_model}; judged file: {out_path.name}", flush=True)
    already = {r["question_id"] for r in load_jsonl(out_path)}

    cond = args.arm or args.condition
    if args.arm or judged_namespace != namespace:
        ledger = Ledger(f"judge_{judged_namespace}", cap_usd=float(args.judge_cap_usd))
    else:
        ledger_name = "judge__cpu" if args.cpu_only else "judge"
        ledger = Ledger(ledger_name, cap_usd=3.0)  # small separate cap; judge calls are tiny
    n_done = 0
    judgments = []
    for entry in hypotheses:
        qid = entry["question_id"]
        if qid in already:
            continue
        q = qid2q.get(qid)
        if q is None:
            print(f"WARNING: {qid} not in reference dataset, skipping")
            continue
        qtype = q["question_type"]
        abstention = qid.endswith("_abs")
        if entry.get("answer_failed"):
            # The answer model returned nothing on every attempt. Spend no judge
            # call; record the question as wrong and marked failed.
            row = {
                "question_id": qid, "condition": cond, "question_type": qtype,
                "abstention": abstention, "judge_model": judge_model,
                "judge_verdict_raw": "not judged: answer failed",
                "label_correct": False, "answer_failed": True,
                "answer_error": entry.get("answer_error", "empty_reply"),
                "prompt_tokens": 0, "completion_tokens": 0, "latency_s": 0.0,
                "cost_usd": 0.0,
            }
            _write_judgment(out_path, row, judgments, cond)
            n_done += 1
            print(f"  {qid} [{qtype}]: False (answer failed, no judge call)", flush=True)
            continue
        prompt = get_anscheck_prompt(qtype, q["question"], q["answer"], entry["hypothesis"],
                                      abstention=abstention)
        est_cost = estimate_judge_usd(len(prompt))
        try:
            ledger.check_room(est_cost)
        except SpendCapHit as e:
            print(f"SPEND CAP HIT, stopping cleanly: {e}")
            break
        result = call_openrouter(judge_model, prompt, max_tokens=10)
        cost = reported_cost(result)
        if result.get("empty_reply"):
            # The judge returned nothing on every attempt. Keep the incurred cost in
            # the ledger, but write no judged row, so a later run judges it again.
            ledger.record(est_cost if cost == NOT_MEASURED else cost,
                          {"question_id": qid, "condition": cond, "judge_empty_reply": True})
            print(f"  {qid} [{qtype}]: JUDGE EMPTY REPLY, not recorded; will be judged again "
                  f"on the next run (ledger ${ledger.total_usd:.4f})", flush=True)
            continue
        ledger.record(est_cost if cost == NOT_MEASURED else cost, {"question_id": qid, "condition": cond})
        label = "yes" in result["content"].lower()
        row = {
            "question_id": qid, "condition": cond, "question_type": qtype,
            "abstention": abstention, "judge_model": judge_model,
            "judge_verdict_raw": result["content"], "label_correct": label,
            "prompt_tokens": result["prompt_tokens"],
            "completion_tokens": result["completion_tokens"],
            "latency_s": result["elapsed_s"],
            "cost_usd": cost,
        }
        _write_judgment(out_path, row, judgments, cond)
        n_done += 1
        print(f"  {qid} [{qtype}{'/_abs' if abstention else ''}]: {label} "
              f"(ledger ${ledger.total_usd:.4f})", flush=True)

    if judgments:
        write_committed(
            lme_paths.ARTIFACT_DIR,
            "judgments",
            {"condition": judged_namespace, "judgments": judgments},
            namespace=judged_namespace,
            merge_key="question_id",
        )
    print(f"Judged {n_done} new entries for {args.condition} "
          f"({len(already)+n_done}/{len(hypotheses)} total).")


if __name__ == "__main__":
    main()
