"""lme_quantity_exit.py summary helpers (Sprint 4b). No database, no dataset text."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "docs/evals/longmemeval/500_run/scripts"


def _load(monkeypatch, tmp_path):
    monkeypatch.setenv("LME_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    data = tmp_path / "longmemeval_s_cleaned.json"
    data.write_text(json.dumps([]))
    monkeypatch.setenv("LME_DATASET_PATH", str(data))
    sys.modules.pop("lme_paths", None)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("lme_quantity_exit_under_test", SCRIPTS / "lme_quantity_exit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_previous_run_reports_injected_but_wrong_per_route(monkeypatch, tmp_path):
    m = _load(monkeypatch, tmp_path)
    prev = {"git_sha": "abc", "aggregate_routes": {
        "sum_money": {"routed": 16, "aggregate_nonempty": 14, "sql_exact_match": 6},
        "count": {"routed": 7, "aggregate_nonempty": 4, "sql_exact_match": 1}}}
    routes = m.previous_run_summary(prev)["aggregate_routes"]
    assert routes["sum_money"]["injected_but_wrong"] == 8 and routes["count"]["injected_but_wrong"] == 3


def test_routes_argument_is_parsed_for_the_on_phase(monkeypatch, tmp_path):
    m = _load(monkeypatch, tmp_path)
    seen = {}
    monkeypatch.setattr(m, "run", lambda phase, limit, routes=None: seen.update(phase=phase, routes=routes))
    assert m.main(["run", "--phase", "on", "--routes", "date_diff, count,sum_money"]) == 0
    assert seen == {"phase": "on", "routes": ("date_diff", "count", "sum_money")}
    assert m.main(["run", "--phase", "off_post"]) == 0
    assert seen["routes"] is None

