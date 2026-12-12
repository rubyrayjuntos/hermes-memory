"""Sprint 4 exit test (ROADMAP item 5): free, deterministic, no hosted model.

Phases, each over every ingested LongMemEval question on the reused *_eval database:
  off_pre   quantity_aggregate off, before the rules backfill. Must match the
            Sprint 3 reference trace byte for byte (injected_sha256).
  off_post  off, after the backfill (state claims can change span overlays).
  on        quantity_aggregate on, after the backfill.

'summarize' joins the phases, the reference trace, the Sprint 3 judge file and
the dataset gold answers into one committed JSON: retrieval completeness per
phase, how many injections changed per category, and the deterministic score
of the SQL aggregate value against the gold number (exact numeric match,
labelled as such; it is NOT the judged answer accuracy, which is not run).

No answer model, no judge, no spend. Traces hold ids, hashes and numbers only.

  python3 lme_quantity_exit.py run --phase off_pre
  python3 lme_quantity_exit.py summarize --out ../artifacts/committed/<file>.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

import lme_paths

lme_paths.ensure_import_paths()
if str(lme_paths.REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(lme_paths.REPO_ROOT))

PHASES = ("off_pre", "off_post", "on")
SPAN_ID_RE = re.compile(r'<span[^>]*\bid="(\d+)"')
AGG_RE = re.compile(r'<aggregate op="(?P<op>[a-z_]+)" item="[^"]*" value="(?P<value>[^"]*)" unit="(?P<unit>[^"]*)" '
                    r'rows="(?P<rows>\d+)"')
_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
_GOLD_NUM = re.compile(r"-?\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?|\b(" + "|".join(_WORDS) + r")\b", re.IGNORECASE)


def gold_number(answer) -> Decimal | None:
    """First number in a LongMemEval gold answer ('$1,250', 'five model kits', '3.5 weeks')."""
    m = _GOLD_NUM.search(str(answer or ""))
    if not m:
        return None
    if m.group(3):
        return Decimal(_WORDS[m.group(3).lower()])
    try:
        return Decimal(m.group(1).replace(",", "") + (m.group(2) or ""))
    except InvalidOperation:
        return None


def parse_aggregate(block: str) -> dict | None:
    m = AGG_RE.search(block or "")
    if not m:
        return None
    value = None if m["value"] == "none" else m["value"]
    return {"op": m["op"], "value": value, "unit": m["unit"], "rows": int(m["rows"])}


def route_bucket(route: str, unit_class: str | None) -> str:
    if route == "sum":
        return "sum_duration" if unit_class == "duration" else "sum_money"
    return route


def _trace_path(phase: str) -> Path:
    return lme_paths.TRACE_DIR / f"quantity_{phase}.jsonl"


def _load_jsonl(path: Path) -> dict:
    out = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                out[row["question_id"]] = row
    return out


def run(phase: str, limit: int | None, routes: tuple[str, ...] | None = None) -> None:
    from scripts.eval_answer_only import apply_baseline

    from hermes_memory.config import load_config
    from hermes_memory.provider import HybridAgeMemoryProvider
    from hermes_memory.quantities import classify_aggregate

    dataset = json.load(open(lme_paths.dataset_path()))
    ckpt = json.load(open(lme_paths.CHECKPOINT_PATH))
    owner_map, done_ingest = ckpt["owner_map"], set(ckpt["done"])
    path = _trace_path(phase)
    done = _load_jsonl(path)
    todo = [q for q in dataset if q["question_id"] in done_ingest and q["question_id"] not in done]
    if limit is not None:
        todo = todo[:limit]
    cfg = load_config()
    apply_baseline(cfg)
    cfg.tiered_injection = True
    cfg.quantity_aggregate = phase == "on"
    if routes is not None:
        cfg.quantity_aggregate_routes = tuple(routes)
    provider = HybridAgeMemoryProvider(config=cfg)
    timings: list[float] = []
    print(f"{phase}: {len(done)} done, {len(todo)} to run", flush=True)
    for q in todo:
        qid = q["question_id"]
        owner = owner_map[qid]
        provider.initialize(session_id=f"{owner}:gen", agent_identity=owner)
        provider.config.tiered_injection = True
        provider.config.quantity_aggregate = phase == "on"
        if routes is not None:
            provider.config.quantity_aggregate_routes = tuple(routes)
        store = provider.store
        real = getattr(store, "aggregate_quantities", None)
        agg_ms: list[float] = []
        if real is not None and phase == "on":
            async def timed(o, aq, _real=real):
                t = time.perf_counter()
                try:
                    return await _real(o, aq)
                finally:
                    agg_ms.append((time.perf_counter() - t) * 1000)
            store.aggregate_quantities = timed
        real_dd = getattr(store, "date_diff_from_turns", None)
        if real_dd is not None and phase == "on":
            async def timed_dd(o, aq, vecs, _real=real_dd):
                t = time.perf_counter()
                try:
                    return await _real(o, aq, vecs)
                finally:
                    agg_ms.append((time.perf_counter() - t) * 1000)
            store.date_diff_from_turns = timed_dd
        t0 = time.monotonic()
        injected = provider.prefetch(q["question"], session_id=f"{owner}:gen:q") or ""
        latency = time.monotonic() - t0
        if real is not None and phase == "on":
            store.aggregate_quantities = real
        if real_dd is not None and phase == "on":
            store.date_diff_from_turns = real_dd
        turn_ids = [int(m) for m in SPAN_ID_RE.findall(injected)]
        sessions_hit, turns_hit = set(), set()
        if turn_ids:
            async def _fetch():
                async with provider.pool.acquire() as conn:
                    return await conn.fetch(
                        "SELECT id, session_id, content FROM conversations WHERE id = ANY($1::bigint[])", turn_ids)
            for row in provider._run(_fetch(), timeout=15):
                sid = row["session_id"]
                stripped = sid.split(":", 1)[1] if ":" in sid else sid
                sessions_hit.add(stripped)
                turns_hit.add((stripped, (row["content"] or "")[:120]))
        ev_sessions = set(q.get("answer_session_ids") or [])
        ev_turns = [(sid, (t.get("content") or "")[:120])
                    for sid, sess in zip(q["haystack_session_ids"], q["haystack_sessions"])
                    for t in sess if t.get("has_answer")]
        aq = classify_aggregate(q["question"])
        row = {
            "question_id": qid,
            "question_type": q["question_type"],
            "phase": phase,
            "injected_sha256": hashlib.sha256(injected.encode()).hexdigest(),
            "injected_chars": len(injected),
            "injected_turn_ids": turn_ids,
            "evidence_session_recall": (len(ev_sessions & sessions_hit) / len(ev_sessions)) if ev_sessions else None,
            "evidence_turn_recall": (sum(1 for e in ev_turns if e in turns_hit) / len(ev_turns)) if ev_turns else None,
            "lookup_latency_s": latency,
            "route": aq.route,
            "route_bucket": route_bucket(aq.route, aq.unit_class),
            "aggregate": parse_aggregate(injected),
            "aggregate_ms": agg_ms[0] if agg_ms else None,
            "routes_enabled": list(provider.config.quantity_aggregate_routes) if phase == "on" else [],
        }
        with open(path, "a") as fh:
            fh.write(json.dumps(row) + "\n")
        if agg_ms:
            timings.extend(agg_ms)
    print(f"{phase}: wrote {path.name}", flush=True)


def _pct(values, q):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    return vals[min(len(vals) - 1, int(round(q * (len(vals) - 1))))]


def completeness(rows: list[dict]) -> dict:
    with_gold = [r for r in rows if r.get("evidence_session_recall") is not None]
    turn = [r["evidence_turn_recall"] for r in rows if r.get("evidence_turn_recall") is not None]
    return {
        "questions_with_gold_sessions": len(with_gold),
        "gold_sessions_all_injected": sum(1 for r in with_gold if r["evidence_session_recall"] == 1.0),
        "gold_session_coverage": (sum(1 for r in with_gold if r["evidence_session_recall"] == 1.0) / len(with_gold))
        if with_gold else None,
        "mean_session_recall": (sum(r["evidence_session_recall"] for r in with_gold) / len(with_gold))
        if with_gold else None,
        "mean_turn_recall": (sum(turn) / len(turn)) if turn else None,
    }


def previous_run_summary(prev: dict) -> dict:
    """Counts only from an earlier exit JSON, so a rerun shows before and after side by side."""
    routes = {b: {k: e.get(k) for k in ("routed", "aggregate_nonempty", "sql_exact_match")}
              for b, e in (prev.get("aggregate_routes") or {}).items()}
    for e in routes.values():
        if e.get("aggregate_nonempty") is not None and e.get("sql_exact_match") is not None:
            e["injected_but_wrong"] = e["aggregate_nonempty"] - e["sql_exact_match"]
    bf = prev.get("backfill") or {}
    return {
        "git_sha": prev.get("git_sha"),
        "backfill": {k: bf.get(k) for k in ("event_rows_added", "quantity_span_live_rows", "rows_by_kind_unit",
                                            "state_claims_written", "state_claims_current",
                                            "turns_with_quantities")},
        "aggregate_routes": routes,
        "questions_with_changed_injection":
            (prev.get("judged_accuracy_flag_on") or {}).get("questions_with_changed_injection"),
    }


def summarize(out: Path, backfill_json: Path | None, judge_file: Path, ref_trace: Path,
              answer_cost_usd: float, judge_cost_usd: float, git_sha: str,
              previous_json: Path | None = None, extra_json: Path | None = None) -> dict:
    dataset = {q["question_id"]: q for q in json.load(open(lme_paths.dataset_path()))}
    phases = {p: _load_jsonl(_trace_path(p)) for p in PHASES}
    ref = _load_jsonl(ref_trace)
    judged = _load_jsonl(judge_file)
    qids = sorted(phases["on"])
    report: dict = {
        "report": "sprint4_quantity_exit",
        "git_sha": git_sha,
        "database": "hermes_memory_eval_lme500_v25 (reused LongMemEval *_eval database, V26 applied)",
        "machine": os.environ.get("LME_MACHINE", "not measured yet"),
        "defaults_changed": False,
        "flag": "quantity_aggregate (default false)",
        "model_calls": 0,
        "scoring_note": (
            "sql_exact_match compares the SQL aggregate value in the injected <aggregate/> line with the first "
            "number in the gold answer (exact numeric match). It is deterministic and free. It is NOT the judged "
            "answer accuracy: no answer model or judge ran for the flag-on condition."),
        "reference": {
            "trace": "docs/evals/longmemeval/500_run/artifacts/baseline-v25/lme_traces/tiered_on.jsonl (gitignored, "
                     "local); summary in artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json",
            "judge_file": "baseline-v25/lme_judged/tiered_on.jsonl (gpt-4o judge, Sprint 3)",
        },
        "phases": {},
    }
    if backfill_json and backfill_json.is_file():
        report["backfill"] = json.loads(backfill_json.read_text())
    if previous_json and previous_json.is_file():
        report["previous_run"] = previous_run_summary(json.loads(previous_json.read_text()))
    if extra_json and extra_json.is_file():
        report.update(json.loads(extra_json.read_text()))  # counts-only sections written by other steps
    for p in PHASES:
        rows = [phases[p][q] for q in qids if q in phases[p]]
        if not rows:
            continue  # a phase not run for this report (Sprint 4b reruns off_post and on only)
        entry = {"questions": len(rows), "retrieval_completeness": completeness(rows),
                 "prefetch_latency_s": {"p50": _pct([r["lookup_latency_s"] for r in rows], 0.5),
                                        "p95": _pct([r["lookup_latency_s"] for r in rows], 0.95)}}
        if p.startswith("off"):
            same = sum(1 for r in rows if r["question_id"] in ref
                       and ref[r["question_id"]].get("injected_sha256") == r["injected_sha256"])
            entry["byte_identical_to_reference"] = same
            entry["reference_rows"] = sum(1 for r in rows if r["question_id"] in ref)
        report["phases"][p] = entry
    report["reference_retrieval_completeness"] = completeness([ref[q] for q in qids if q in ref])

    by_type: dict = {}
    for qid in qids:
        on, off = phases["on"][qid], phases["off_post"].get(qid)
        t = on["question_type"]
        e = by_type.setdefault(t, {"n": 0, "injection_changed_vs_off_post": 0, "injection_changed_vs_reference": 0,
                                   "routed_to_aggregate": 0, "aggregate_nonempty": 0,
                                   "sprint3_judged_correct": 0})
        e["n"] += 1
        if off is not None and off["injected_sha256"] != on["injected_sha256"]:
            e["injection_changed_vs_off_post"] += 1
        if qid in ref and ref[qid].get("injected_sha256") != on["injected_sha256"]:
            e["injection_changed_vs_reference"] += 1
        if on["route"] != "lookup":
            e["routed_to_aggregate"] += 1
        if on["aggregate"] and on["aggregate"]["value"] is not None:
            e["aggregate_nonempty"] += 1
        if judged.get(qid, {}).get("label_correct"):
            e["sprint3_judged_correct"] += 1
    report["by_question_type"] = by_type

    buckets: dict = {}
    per_q = []
    for qid in qids:
        on = phases["on"][qid]
        if on["route"] == "lookup":
            continue
        b = on["route_bucket"]
        e = buckets.setdefault(b, {"routed": 0, "gold_numeric": 0, "aggregate_nonempty": 0, "sql_exact_match": 0,
                                   "sprint3_judged_correct": 0, "by_question_type": {}})
        e["routed"] += 1
        e["by_question_type"][on["question_type"]] = e["by_question_type"].get(on["question_type"], 0) + 1
        gold = gold_number(dataset[qid]["answer"])
        agg = on["aggregate"] or {}
        val = None
        if agg.get("value") is not None:
            try:
                val = Decimal(agg["value"])
            except InvalidOperation:
                val = None
        match = gold is not None and val is not None and abs(val - gold) < Decimal("0.000001")
        e["gold_numeric"] += int(gold is not None)
        e["aggregate_nonempty"] += int(val is not None)
        e["sql_exact_match"] += int(match)
        e["sprint3_judged_correct"] += int(bool(judged.get(qid, {}).get("label_correct")))
        per_q.append({"question_id": qid, "question_type": on["question_type"], "route": b,
                      "aggregate_rows": agg.get("rows", 0), "aggregate_nonempty": val is not None,
                      "sql_exact_match": match, "gold_numeric": gold is not None,
                      "injection_changed_vs_off_post": phases["off_post"].get(qid, {}).get("injected_sha256")
                      != on["injected_sha256"]})
    for e in buckets.values():
        e["sql_exact_match_rate_of_routed"] = (e["sql_exact_match"] / e["routed"]) if e["routed"] else None
        # Sprint 4b: a nonempty aggregate that is not the gold number (what hurt multi-session).
        e["injected_but_wrong"] = e["aggregate_nonempty"] - e["sql_exact_match"]
    report["routes_enabled_on"] = sorted({r for q in qids for r in phases["on"][q].get("routes_enabled", [])})
    report["aggregate_routes"] = buckets
    report["routed_questions"] = per_q
    agg_ms = [phases["on"][q].get("aggregate_ms") for q in qids]
    report["aggregate_statement_ms"] = {"calls": sum(1 for v in agg_ms if v is not None),
                                        "p50": _pct(agg_ms, 0.5), "p95": _pct(agg_ms, 0.95),
                                        "gate_p95_ms": 40}
    by_route: dict = {}
    for q in qids:
        v = phases["on"][q].get("aggregate_ms")
        if v is not None:
            by_route.setdefault(phases["on"][q]["route_bucket"], []).append(v)
    report["aggregate_statement_ms_by_route"] = {
        b: {"calls": len(v), "p50": _pct(v, 0.5), "p95": _pct(v, 0.95)} for b, v in sorted(by_route.items())}
    changed = [q for q in qids if phases["off_post"].get(q, {}).get("injected_sha256")
               != phases["on"][q]["injected_sha256"]]
    n_all = len(qids)
    report["judged_accuracy_flag_on"] = {
        "status": "not run, awaiting Ray's go",
        "questions_with_changed_injection": len(changed),
        "estimate_usd_changed_only": round((answer_cost_usd + judge_cost_usd) * len(changed) / 500, 2),
        "estimate_usd_full_500": round((answer_cost_usd + judge_cost_usd) * n_all / 500, 2),
        "cost_basis": ("Sprint 3 baseline arm answer_cost_usd + judge_cost_usd over 500 questions, "
                       "docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json"),
    }
    if extra_json and extra_json.is_file():
        extra = json.loads(extra_json.read_text())
        if "judged_accuracy_flag_on" in extra:
            report["judged_accuracy_flag_on"].update(extra["judged_accuracy_flag_on"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--phase", choices=PHASES, required=True)
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--routes", default=None,
                   help="comma list for quantity_aggregate_routes in the on phase (default: the config default)")
    s = sub.add_parser("summarize")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--backfill-json", type=Path, default=None)
    s.add_argument("--judge-file", type=Path, required=True)
    s.add_argument("--reference-trace", type=Path, default=Path(os.environ.get("LME_REFERENCE_TRACE", "")))
    s.add_argument("--answer-cost-usd", type=float, default=2.307908)
    s.add_argument("--judge-cost-usd", type=float, default=0.3014125)
    s.add_argument("--git-sha", default="not recorded")
    s.add_argument("--previous-json", type=Path, default=None,
                   help="an earlier exit JSON; its counts are embedded as previous_run")
    s.add_argument("--extra-json", type=Path, default=None,
                   help="counts-only JSON merged into the report (for example the judged section)")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        routes = tuple(x.strip() for x in args.routes.split(",") if x.strip()) if args.routes else None
        run(args.phase, args.limit, routes)
    else:
        summarize(args.out, args.backfill_json, args.judge_file, args.reference_trace,
                  args.answer_cost_usd, args.judge_cost_usd, args.git_sha, args.previous_json, args.extra_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
