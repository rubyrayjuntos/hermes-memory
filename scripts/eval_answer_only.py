#!/usr/bin/env python3
"""Answer-only eval harness.

The every-PR smoke is the fixture path (no hosted model, no database).
A live LongMemEval answer pass is the runbook, not this module's default.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

NOT_MEASURED = "not measured yet"
LANDING_MIN = 0.98
FORBIDDEN_PORTS = (5450, 5452)
FORBIDDEN_DATABASES = ("hermes_memory", "hermes_memory_installed")
MACHINE_T1000 = "Ray's Quadro T1000 4 GB"
MACHINE_CPU_ONLY = "CPU-only on T1000 host"
UNMEASURED_MACHINES = {"8-16 GB", "8-16GB", "modest-ram", "modest ram"}
OPTIONAL_MODULES = (
    "typed_quantities",
    "lexical_arm",
    "question_router",
    "adaptive_k",
    "query_time_extraction",
    "doc_tools",
    "small_models",
)
ACCESSIBILITY_KEYS = (
    "llm_calls_per_100_turns",
    "cost_per_correct_answer",
    "peak_ram",
    "peak_vram",
    "cpu_only",
    "offline",
    "retrieval_latency",
    "ingest_throughput",
    "bytes_sent_externally",
    "per_module_gain",
)
RAW_TEXT_KEYS = {
    "body",
    "content",
    "turn_text",
    "haystack",
    "haystack_text",
    "haystack_sessions",
    "injected_text",
    "user_content",
    "assistant_content",
    "raw",
    "raw_text",
}
_EVAL_SEGMENT = re.compile(r"(^|_)eval($|_)")
_PORT_KEYWORD = re.compile(r"(?:^|\s)port\s*=\s*(\d+)\b")
_DB_KEYWORD = re.compile(r"(?:dbname|database)\s*=\s*(\S+)")

# Historical pattern. "_" is a word character, so this rejects
# hermes_memory_eval_longmemeval_500. Acceptance uses _EVAL_SEGMENT.
HISTORICAL_EVAL_BOUNDARY = re.compile(r"_eval\b")

LANDING_SQL = """
SELECT
  COUNT(*) FILTER (
    WHERE content IS NOT NULL AND btrim(content) <> ''
  ) AS landable,
  COUNT(*) FILTER (
    WHERE content IS NOT NULL AND btrim(content) <> ''
      AND embedding IS NOT NULL
  ) AS landed
FROM conversations
"""


def dsn_port(dsn: str) -> int | None:
    if "://" in dsn:
        port = urlparse(dsn).port
        if port is not None:
            return int(port)
    match = _PORT_KEYWORD.search(dsn)
    if match:
        return int(match.group(1))
    return None


def database_name(dsn: str) -> str:
    if "://" in dsn:
        name = urlparse(dsn).path.lstrip("/").split("/")[0]
        if name:
            return name
    match = _DB_KEYWORD.search(dsn)
    if match:
        return match.group(1)
    raise SystemExit("refusing: DSN has no database name")


def validate_harness_dsn(dsn: str) -> str:
    """Return the database name, or exit. Does not connect.

    An eval name has ``eval`` as its own segment (``(^|_)eval($|_)``).
    ``hermes_release_gate_*`` is not an eval database for this harness.
    """
    port = dsn_port(dsn)
    if port in FORBIDDEN_PORTS:
        raise SystemExit(f"refusing: port {port} is out of scope")
    name = database_name(dsn)
    if name == "hermes_memory_installed":
        raise SystemExit("refusing: hermes_memory_installed")
    if name == "hermes_memory" or _EVAL_SEGMENT.search(name) is None:
        raise SystemExit(f"refusing: DSN must name an _eval segment (got {name})")
    return name


def reject_reuse_dsn(argv: list[str]) -> None:
    for arg in argv:
        normalized = arg.replace("_", "-")
        if normalized == "--reuse-dsn" or normalized.startswith("--reuse-dsn="):
            raise SystemExit("refusing: --reuse-dsn is not a harness flag")


def assert_landing_ratio(landed: int, landable: int) -> None:
    if landable <= 0 or (landed / landable) < LANDING_MIN:
        raise SystemExit(
            f"landing gate refused: landed={landed} landable={landable}"
        )


def run_landing_gate(*, landed, landable, answer, questions, vertex_fraction=None):
    """Call ``answer`` only after the embedding gate passes.

    ``vertex_fraction`` is printed by callers as a diagnostic. It does not
    decide the gate. Issue #118 is why.
    """
    assert_landing_ratio(landed, landable)
    rows = []
    for question in questions:
        started = time.perf_counter()
        api = answer(question) or {}
        latency_s = time.perf_counter() - started
        rows.append({"question_id": question, **record_api_usage(api, latency_s=latency_s)})
    return {
        "questions": rows,
        "vertex_fraction": vertex_fraction if vertex_fraction is not None else NOT_MEASURED,
    }


def refuse_if_head_missing(*, applied_versions, expected, apply_migrations=None) -> None:
    """Exit when migration_history is behind the on-disk head.

    ``apply_migrations`` is accepted so a caller cannot sneak an apply
    through this function. It is never called.
    """
    del apply_migrations
    missing = [version for version in expected if version not in set(applied_versions)]
    if missing:
        raise SystemExit("refusing: migration head missing " + ", ".join(missing))


def landing_counts_from_row(row) -> tuple[int, int]:
    """Return ``(landed, landable)``.

    ``LANDING_SQL`` selects landable first, then landed.
    """
    landable = int(row[0])
    landed = int(row[1])
    return landed, landable


def read_landing_counts(dsn: str) -> tuple[int, int]:
    """SELECT embedding coverage. Does not use the provider pool or apply migrations."""
    import psycopg

    try:
        with psycopg.connect(dsn) as conn:
            row = conn.execute(LANDING_SQL).fetchone()
    except Exception as exc:
        raise SystemExit("refusing: could not read landing counts") from exc
    if row is None:
        raise SystemExit("refusing: landing counts missing")
    return landing_counts_from_row(row)


def read_applied_versions(dsn: str) -> list[str]:
    """SELECT migration_history. Does not apply migrations and does not log the DSN."""
    import psycopg

    try:
        with psycopg.connect(dsn) as conn:
            rows = conn.execute("SELECT version FROM migration_history").fetchall()
    except Exception as exc:
        raise SystemExit("refusing: could not read migration_history") from exc
    return [row[0] for row in rows]


def preflight_schema(dsn: str, *, read_versions, expected) -> None:
    validate_harness_dsn(dsn)
    refuse_if_head_missing(
        applied_versions=read_versions(dsn),
        expected=expected,
        apply_migrations=None,
    )


def assert_answer_only(*, before: int, after: int, write_attempted: bool) -> None:
    if write_attempted:
        raise SystemExit("refusing: answer-only arm does not write conversations")
    if before != after:
        raise SystemExit(f"refusing: conversations count changed {before} -> {after}")


def _reject_raw_text(obj) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in RAW_TEXT_KEYS and isinstance(value, str) and value.strip():
                raise ValueError(f"refusing raw turn text in {key}")
            _reject_raw_text(value)
    elif isinstance(obj, list):
        for item in obj:
            _reject_raw_text(item)


def write_harness_json(payload, path) -> None:
    _reject_raw_text(payload)
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, indent=2) + "\n")


def accessibility_metrics(collected: dict | None = None) -> dict:
    block = {key: NOT_MEASURED for key in ACCESSIBILITY_KEYS}
    for key, value in (collected or {}).items():
        if key in block and value is not None:
            block[key] = value
    return block


def machine_label(name: str | None) -> str:
    if name is None or str(name).strip() == "" or name in UNMEASURED_MACHINES:
        return NOT_MEASURED
    return str(name)


def record_api_usage(api_result: dict | None, *, latency_s) -> dict:
    """Record tokens, latency, and cost only when the API returned them.

    A missing dollar figure stays ``not measured yet``. This function does
    not multiply tokens by a price sheet.
    """
    usage = (api_result or {}).get("usage") or {}
    cost = usage.get("cost")
    if cost is None:
        cost = (api_result or {}).get("cost")
    if cost is None:
        cost = NOT_MEASURED
    return {
        "prompt_tokens": usage["prompt_tokens"] if "prompt_tokens" in usage else NOT_MEASURED,
        "completion_tokens": (
            usage["completion_tokens"] if "completion_tokens" in usage else NOT_MEASURED
        ),
        "latency_s": latency_s,
        "cost": cost,
    }


def reported_cost(api_result: dict | None):
    return record_api_usage(api_result, latency_s=NOT_MEASURED)["cost"]


def apply_baseline(cfg) -> None:
    """Zero-extra-LLM baseline. Does not write a profile or ~/.hermes."""
    cfg.retrieval_mode = "vector"
    cfg.extract_mode = "rules_only"
    cfg.extract_url = ""
    cfg.extract_model = ""
    cfg.min_similarity = 0.58
    cfg.optional_modules = {name: False for name in OPTIONAL_MODULES}


def count_memory_llm_calls(cfg, invoke) -> int:
    """Call ``invoke`` only when this config would actually call an extract model.

    The returned integer is that call count. The chat model that writes the
    reply is not an extract call and is not counted here.
    """
    url = str(getattr(cfg, "extract_url", "") or "").strip()
    model = str(getattr(cfg, "extract_model", "") or "").strip()
    mode = str(getattr(cfg, "extract_mode", "rules_only") or "rules_only")
    if mode == "rules_only" and not url and not model:
        return 0
    invoke()
    return 1


def build_report(*, machine, collected, llm_calls_made, questions) -> dict:
    return {
        "machine": machine_label(machine),
        "min_similarity": 0.58,
        "baseline": {
            "retrieval_mode": "vector",
            "extract_mode": "rules_only",
            "extract_url": None,
            "extract_model": None,
            "optional_modules": {name: False for name in OPTIONAL_MODULES},
            "llm_calls_made": llm_calls_made,
        },
        "accessibility": accessibility_metrics(collected),
        "questions": questions,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--fixture-landed", type=int)
    parser.add_argument("--fixture-landable", type=int)
    parser.add_argument("--machine", default=None)
    parser.add_argument("--questions", type=int, default=1)
    parser.add_argument("--json-out", default=None)
    return parser


def main(argv=None, *, connect=None, answer=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    reject_reuse_dsn(argv)
    args = _parser().parse_args(argv)
    validate_harness_dsn(args.dsn)
    if args.fixture_landed is None or args.fixture_landable is None:
        raise SystemExit(
            "refusing: the every-PR smoke is the fixture. "
            "A live answer pass is docs/evals/longmemeval/500_run/RUNBOOK.md"
        )
    del connect  # the fixture smoke does not connect
    if answer is None:
        def answer(_question):
            return {"usage": {}}
    gated = run_landing_gate(
        landed=args.fixture_landed,
        landable=args.fixture_landable,
        answer=answer,
        questions=[f"fixture-question-{i}" for i in range(1, args.questions + 1)],
    )

    class _Cfg:
        retrieval_mode = "hybrid"
        extract_mode = "rules_then_model"
        extract_url = "http://127.0.0.1:9"
        extract_model = "unset-by-baseline"
        min_similarity = 0.55

    cfg = _Cfg()
    apply_baseline(cfg)
    calls = count_memory_llm_calls(cfg, lambda: None)
    per_100 = (calls * 100 / args.fixture_landable) if args.fixture_landable else NOT_MEASURED
    report = build_report(
        machine=args.machine,
        collected={"llm_calls_per_100_turns": per_100},
        llm_calls_made=calls,
        questions=[
            {
                "question_id": row["question_id"],
                "prompt_tokens": row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
                "latency_s": row["latency_s"],
                "cost": row["cost"],
            }
            for row in gated["questions"]
        ],
    )
    if args.json_out:
        write_harness_json(report, args.json_out)
    else:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
