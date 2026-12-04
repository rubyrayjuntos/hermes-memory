"""Portable path resolution for the LongMemEval 500-run harness.

All scripts import from here instead of hard-coding a developer home
directory. External inputs (dataset) and writable outputs (checkpoint,
traces, ledgers) are overridable via env vars.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
RUN_DIR = SCRIPTS_DIR.parent
# scripts → 500_run → longmemeval → evals → docs → repo root
REPO_ROOT = SCRIPTS_DIR.parents[4]


def ensure_import_paths() -> None:
    """Put hermes-memory src + this scripts dir on sys.path (idempotent)."""
    src = Path(os.environ.get("HERMES_MEMORY_SRC", str(REPO_ROOT / "src"))).resolve()
    for candidate in (src, SCRIPTS_DIR):
        text = str(candidate)
        if text not in sys.path:
            sys.path.insert(0, text)


ARTIFACT_DIR = Path(
    os.environ.get("LME_ARTIFACT_DIR", str(RUN_DIR / "artifacts"))
).resolve()
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

CHECKPOINT_PATH = Path(
    os.environ.get("LME_INGEST_CHECKPOINT", str(ARTIFACT_DIR / "lme_full_ingest_checkpoint.json"))
)
LOCK_PATH = Path(
    os.environ.get("LME_INGEST_LOCK", str(ARTIFACT_DIR / "lme_full_ingest.lock"))
)
TRACE_DIR = Path(os.environ.get("LME_TRACE_DIR", str(ARTIFACT_DIR / "lme_traces")))
JUDGE_DIR = Path(os.environ.get("LME_JUDGE_DIR", str(ARTIFACT_DIR / "lme_judged")))
LEDGER_DIR = Path(os.environ.get("LME_LEDGER_DIR", str(ARTIFACT_DIR / "lme_ledgers")))
GROWTH_RESULTS_PATH = Path(
    os.environ.get("LME_GROWTH_RESULTS", str(ARTIFACT_DIR / "growth_check_results.json"))
)

SUBSET_50_PATH = RUN_DIR / "lme_fullcontext_50_subset.json"
LEAK_RESULTS_PATH = RUN_DIR / "lme_leak_test_results.json"
FROZEN_PATH = REPO_ROOT / "docs" / "evals" / "longmemeval" / "dryrun_20_questions_frozen.json"

for _dir in (TRACE_DIR, JUDGE_DIR, LEDGER_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


def dataset_path() -> Path:
    """Resolve longmemeval_s_cleaned.json, preferring LME_DATASET_PATH."""
    env = os.environ.get("LME_DATASET_PATH")
    if env:
        path = Path(env).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"LME_DATASET_PATH does not exist: {path}")
        return path
    candidates = [
        REPO_ROOT.parent / "LongMemEval" / "data" / "longmemeval_s_cleaned.json",
        Path.home() / "Documents" / "Codex" / "LongMemEval" / "data" / "longmemeval_s_cleaned.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "LongMemEval dataset not found. Set LME_DATASET_PATH to "
        "data/longmemeval_s_cleaned.json from LongMemEval @ 9e0b455f."
    )
