"""Generation for tiered_off / tiered_on, using hermes-memory's real
provider.prefetch() against the already-ingested eval database. Records:
  - lookup latency (wall time of the prefetch() call itself)
  - injected token estimate (len(injected_text)/4, consistent proxy with
    the rest of this harness -- not billed, so an exact tokenizer isn't
    required)
  - retrieval recall: which evidence sessions/turns (LongMemEval's
    answer_session_ids + has_answer-flagged turns) appear among the turn
    ids actually present in the injected text block, at both session and
    turn level.
  - any #118/#119-shaped log events observed during this question's
    prefetch (best-effort grep of recent provider logger output is not
    wired here; #118/#119 are ingest-time events already captured in
    lme_full_ingest.log, so this script reports ingest-time events only
    by reference, not by re-detecting them at read time).

Only runs on questions already present in the ingest checkpoint's "done"
map -- anything not yet landed is skipped and reported as pending so a
partial-ingest run doesn't silently generate against an empty/partial
owner.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time

# Before hermes_memory imports the embedder. An empty string hides every GPU.
if "--cpu-only" in sys.argv:
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["LME_MACHINE"] = "CPU-only on T1000 host"

import lme_paths

lme_paths.ensure_import_paths()
if str(lme_paths.REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(lme_paths.REPO_ROOT))

from lme_openrouter_client import (  # noqa: E402
    ANSWER_MODEL,
    Ledger,
    SpendCapHit,
    call_openrouter,
    estimate_answer_usd,
)
from scripts.eval_answer_only import (  # noqa: E402
    NOT_MEASURED,
    apply_baseline,
    assert_landing_ratio,
    count_memory_llm_calls,
    preflight_schema,
    read_applied_versions,
    read_landing_counts,
    reported_cost,
    write_harness_json,  # noqa: E402
)
from scripts.eval_rerun import (  # noqa: E402
    ResourceSampler,
    completion_namespace,
    publish_retrieval_trace,
    wrap_phase,
    write_committed,
)
from scripts.eval_sweep_arms import (  # noqa: E402
    ANSWER_CAP_USD_DEFAULT,
    ARM_ORDER,
    SWEEP_ARMS,
    answer_failure_fields,
    apply_arm,
    arm_namespace,
    claims_gate,
    config_record_from_cfg,
    extract_injected_turn_ids,
    restrict_to_qids,
    skip_filename,
)

from hermes_memory.config import load_config  # noqa: E402
from hermes_memory.provider import HybridAgeMemoryProvider  # noqa: E402
from hermes_memory.schema_guard import list_expected_versions  # noqa: E402

DATASET_PATH = lme_paths.dataset_path()
INGEST_CHECKPOINT = lme_paths.CHECKPOINT_PATH
TRACE_DIR = lme_paths.TRACE_DIR
TRACE_DIR.mkdir(parents=True, exist_ok=True)

GEN_LENGTH = 500
HISTORY_TEMPLATE = (
    "I will give you several history chats between you and a user. "
    "Please answer the question based on the relevant chat history.\n\n\n"
    "History Chats:\n\n{}\n\nCurrent Date: {}\nQuestion: {}\nAnswer:"
)
SPAN_ID_RE = re.compile(r'<span[^>]*\bid="(\d+)"')


def load_trace(condition: str) -> dict:
    path = TRACE_DIR / f"{condition}.jsonl"
    done = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                done[row["question_id"]] = row
    return done


def append_trace(condition: str, row: dict) -> None:
    with open(TRACE_DIR / f"{condition}.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


def evidence_ground_truth(q: dict) -> tuple[set[str], list[tuple[str, str]]]:
    """Returns (evidence_session_ids, [(session_id, content_prefix), ...])
    for has_answer-flagged turns -- the turn-level recall unit."""
    evidence_sessions = set(q.get("answer_session_ids") or [])
    evidence_turns = []
    for sess_id, sess in zip(q["haystack_session_ids"], q["haystack_sessions"]):
        for turn in sess:
            if turn.get("has_answer"):
                evidence_turns.append((sess_id, (turn.get("content") or "")[:120]))
    return evidence_sessions, evidence_turns


def _turn_summary(turn_id: int, content: str) -> str:
    return f"turn {turn_id}, {len(content or '')} characters"


def _count_claims(dsn: str) -> int:
    """Read-only count of claims rows, for the hybrid arm's gate and its record."""
    import psycopg

    try:
        with psycopg.connect(dsn) as conn:
            return int(conn.execute("SELECT count(*) FROM claims").fetchone()[0])
    except Exception as exc:
        raise SystemExit("refusing: could not count claims rows") from exc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--condition", choices=["tiered_off", "tiered_on"])
    ap.add_argument("--arm", choices=ARM_ORDER,
                    help="Sprint 3 fixed sweep arm (one factor from the tiered_on baseline); "
                         "use instead of --condition")
    ap.add_argument("--answer-cap-usd", type=float, default=ANSWER_CAP_USD_DEFAULT,
                    help="spend cap for this arm's own ledger; the cap stops the run cleanly "
                         "and a later run resumes. Ignored for --condition (shared $15 ledger)")
    ap.add_argument("--cpu-only", action="store_true")
    ap.add_argument("--limit", type=int, default=None,
                    help="manual or weekly live smoke, for example 30; omit for the full set")
    ap.add_argument("--qids-file", default=None,
                    help="answer only the question ids listed in this file (one per line), for "
                         "example the questions whose injection an arm changed")
    args = ap.parse_args()
    if bool(args.condition) == bool(args.arm):
        ap.error("give exactly one of --condition or --arm")
    if args.arm:
        namespace = arm_namespace(args.arm)
        if args.cpu_only:
            namespace = f"{namespace}__cpu"
    else:
        namespace = completion_namespace(args.condition, cpu_only=args.cpu_only)

    def _run() -> None:
        _generate(args, namespace)

    wrap_phase(
        "answer",
        _run,
        sampler=ResourceSampler(),
        machine=os.environ.get("LME_MACHINE"),
        cpu_only=args.cpu_only,
        log_path=lme_paths.ARTIFACT_DIR / "committed" / f"answer_resource_log_{namespace}.json",
        env=os.environ,
    )


def _generate(args, namespace: str) -> None:
    arm = SWEEP_ARMS[args.arm] if args.arm else None
    label = args.arm or args.condition
    tiered_on = arm.tiered_injection if arm else args.condition == "tiered_on"

    dataset = json.load(open(DATASET_PATH))
    dataset_by_id = {q["question_id"]: q for q in dataset}
    ckpt = json.load(open(INGEST_CHECKPOINT))
    owner_map = ckpt["owner_map"]
    ingested_qids = set(ckpt["done"].keys())

    done = load_trace(namespace)
    remaining = [qid for qid in dataset_by_id if qid in ingested_qids and qid not in done]
    remaining = restrict_to_qids(remaining, getattr(args, "qids_file", None))
    if args.limit is not None:
        remaining = remaining[:args.limit]
    not_yet_ingested = [qid for qid in dataset_by_id if qid not in ingested_qids]
    print(f"{label}: {len(done)} done, {len(remaining)} remaining "
          f"(ingested so far), {len(not_yet_ingested)} not yet ingested", flush=True)

    if arm:
        ledger = Ledger(f"{namespace}", cap_usd=float(args.answer_cap_usd))
    else:
        ledger_name = "main_three__cpu" if args.cpu_only else "main_three"
        ledger = Ledger(ledger_name, cap_usd=15.0)
    cfg = load_config()
    preflight_schema(
        cfg.dsn,
        read_versions=read_applied_versions,
        expected=list_expected_versions(),
    )
    landed, landable = read_landing_counts(cfg.dsn)
    print(f"landing gate: landed={landed} landable={landable}; vertex fraction: {NOT_MEASURED}", flush=True)
    assert_landing_ratio(landed, landable)
    apply_baseline(cfg)
    claim_rows = None
    if arm:
        apply_arm(cfg, arm)  # restore is not needed: this process exits after the arm
        if arm.requires_claims:
            claim_rows = _count_claims(cfg.dsn)
            reason = claims_gate(claim_rows)
            if reason:
                print(f"ARM {args.arm} {reason}", flush=True)
                write_harness_json(
                    {"arm": args.arm, "reason": reason, "claim_rows": claim_rows},
                    lme_paths.ARTIFACT_DIR / "committed" / skip_filename(namespace),
                )
                return
        print(f"arm {args.arm}: {arm.config_record(full_span_cap=cfg.full_span_cap, pointer_cap=cfg.pointer_cap)}",
              flush=True)
    memory_calls = count_memory_llm_calls(cfg, lambda: None)
    cfg.tiered_injection = tiered_on
    run_config = config_record_from_cfg(cfg)  # what prefetch will actually use
    provider = HybridAgeMemoryProvider(config=cfg)
    provider.config.queue_maxsize = 4096
    provider.config.tiered_injection = tiered_on
    published = []
    metrics = []

    for qid in remaining:
        q = dataset_by_id[qid]
        owner = owner_map[qid]
        provider.initialize(session_id=f"{owner}:gen", agent_identity=owner)
        provider.config.tiered_injection = tiered_on  # re-assert every call

        t0 = time.monotonic()
        injected = provider.prefetch(q["question"], session_id=f"{owner}:gen:q")
        lookup_latency_s = time.monotonic() - t0

        if arm and arm.retrieval_mode == "hybrid":
            turn_ids = extract_injected_turn_ids(injected or "")
        else:
            turn_ids = [int(m) for m in SPAN_ID_RE.findall(injected or "")]
        session_ids_hit, turn_contents_hit = set(), []
        trace_ids, trace_hashes, trace_summaries = [], [], []
        if turn_ids:
            async def _fetch():
                async with provider.pool.acquire() as conn:
                    return await conn.fetch(
                        "SELECT id, session_id, content FROM conversations WHERE id = ANY($1::bigint[])",
                        turn_ids,
                    )
            rows = provider._run(_fetch(), timeout=15)
            for row in rows:
                sid = row["session_id"]
                stripped = sid.split(":", 1)[1] if ":" in sid else sid
                session_ids_hit.add(stripped)
                content = row["content"] or ""
                turn_contents_hit.append((stripped, content[:120]))
                trace_ids.append(int(row["id"]))
                trace_hashes.append(hashlib.sha256(content.encode()).hexdigest())
                trace_summaries.append(_turn_summary(int(row["id"]), content))

        evidence_sessions, evidence_turns = evidence_ground_truth(q)
        session_recall = (
            len(evidence_sessions & session_ids_hit) / len(evidence_sessions)
            if evidence_sessions else None
        )
        turn_hit_set = set(turn_contents_hit)
        turn_recall = (
            sum(1 for et in evidence_turns if et in turn_hit_set) / len(evidence_turns)
            if evidence_turns else None
        )

        prompt = HISTORY_TEMPLATE.format(injected, q["question_date"], q["question"])
        est_cost = estimate_answer_usd(len(prompt), GEN_LENGTH)
        try:
            ledger.check_room(est_cost)
        except SpendCapHit as e:
            print(f"SPEND CAP HIT, stopping cleanly: {e}")
            break
        result = call_openrouter(ANSWER_MODEL, prompt, GEN_LENGTH)
        cost = reported_cost(result)
        ledger.record(est_cost if cost == NOT_MEASURED else cost, {"question_id": qid, "condition": label})
        if trace_ids:
            published.append(publish_retrieval_trace({
                "question_id": qid,
                "turn_ids": trace_ids,
                "turn_hashes": trace_hashes,
                "summaries": trace_summaries,
            }))

        row = {
            "question_id": qid, "condition": label, "model": ANSWER_MODEL,
            "temperature": 0.0, "max_tokens": GEN_LENGTH,
            "hypothesis": result["content"], "prompt_tokens": result["prompt_tokens"],
            "completion_tokens": result["completion_tokens"], "cost_usd": cost,
            "lookup_latency_s": lookup_latency_s,
            "injected_chars": len(injected),
            "injected_tokens_est": len(injected) / 4,
            "injected_sha256": __import__("hashlib").sha256(injected.encode()).hexdigest(),
            "injected_turn_ids": turn_ids,
            "evidence_session_ids": sorted(evidence_sessions),
            "evidence_session_recall": session_recall,
            "evidence_turn_count": len(evidence_turns),
            "evidence_turn_recall": turn_recall,
            "spans_injected": len(turn_ids),
            "sessions_injected": len(session_ids_hit),
        }
        row["arm_config"] = run_config
        if arm:
            row["arm"] = args.arm
            if claim_rows is not None:
                row["claim_rows"] = claim_rows
        row.update(answer_failure_fields(result))
        append_trace(namespace, row)
        metrics.append({
            "question_id": qid,
            "condition": label,
            "prompt_tokens": result["prompt_tokens"],
            "completion_tokens": result["completion_tokens"],
            "lookup_latency_s": lookup_latency_s,
            "cost_usd": cost,
            "evidence_session_recall": session_recall,
            "evidence_turn_recall": turn_recall,
            "llm_calls_made": memory_calls,
        })
        if row.get("answer_failed"):
            print(f"  {qid}: ANSWER FAILED ({row['answer_error']}), recorded as a failed answer",
                  flush=True)
        print(f"  {qid}: lookup {lookup_latency_s*1000:.0f}ms, inj {len(injected)}c, "
              f"sess_recall={session_recall}, turn_recall={turn_recall}, "
              f"cost={cost} (ledger ${ledger.total_usd:.4f})", flush=True)

    if published:
        write_committed(
            lme_paths.ARTIFACT_DIR,
            "retrieval_traces",
            {"traces": published},
            namespace=namespace,
            merge_key="question_id",
        )
    if metrics:
        write_committed(
            lme_paths.ARTIFACT_DIR,
            "per_question_metrics",
            {"questions": metrics},
            namespace=namespace,
            merge_key="question_id",
        )
    provider.shutdown()
    if not_yet_ingested:
        print(f"NOTE: {len(not_yet_ingested)} questions not yet ingested, "
              f"re-run this script after ingest catches up.")


if __name__ == "__main__":
    main()
