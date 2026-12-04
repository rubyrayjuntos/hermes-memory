"""The 500-run ingest script loads, parses its flags and reads the dataset.

The v1.1.0 script referenced an undefined DATASET_PATH and crashed before
ingesting anything. These tests import the real script file.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "docs/evals/longmemeval/500_run/scripts"


@pytest.fixture
def ingest(monkeypatch, tmp_path):
    monkeypatch.setenv("LME_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    data = tmp_path / "longmemeval_s_cleaned.json"
    data.write_text(json.dumps([{"question_id": "qa", "haystack_sessions": [],
                                 "haystack_dates": [], "haystack_session_ids": []}]))
    monkeypatch.setenv("LME_DATASET_PATH", str(data))
    sys.modules.pop("lme_paths", None)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("lme_full_ingest_under_test",
                                                  SCRIPTS / "lme_full_ingest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("lme_paths", None)


def test_dataset_loads_through_lme_paths(ingest):
    assert [q["question_id"] for q in ingest.load_dataset()] == ["qa"]


def test_no_module_level_dataset_path_name_is_needed(ingest):
    assert not hasattr(ingest, "DATASET_PATH")


def test_flags_parse_shards_cache_profile_and_question_filter(ingest, tmp_path):
    args = ingest.parse_args(["--shards", "4", "--shard-index", "2", "--embed-cache",
                              str(tmp_path), "--profile", "--profile-arm", "B",
                              "--only", "ids.json", "--limit", "3"])
    assert (args.shards, args.shard_index, args.profile, args.profile_arm) == (4, 2, True, "B")
    assert args.embed_cache == str(tmp_path) and args.limit == 3
    with pytest.raises(SystemExit):
        ingest.parse_args(["--shards", "4", "--shard-index", "4"])
    assert ingest.parse_args([]).shards == 1


def test_checkpoint_path_is_per_shard(ingest):
    args = ingest.parse_args(["--shards", "3", "--shard-index", "1"])
    assert ingest.checkpoint_path(args).name.endswith(".shard1of3.json")
    assert ingest.checkpoint_path(ingest.parse_args([])) == ingest.CHECKPOINT_PATH


def test_question_filter_keeps_dataset_order(ingest, tmp_path):
    ids = tmp_path / "ids.json"
    ids.write_text(json.dumps({"question_ids": ["q3", "q1"]}))
    data = [{"question_id": f"q{i}"} for i in range(1, 5)]
    rows = ingest.pick_questions(data, ingest.parse_args(["--only", str(ids)]))
    assert [(o, q["question_id"]) for o, q in rows] == [(1, "q1"), (3, "q3")]
    rows = ingest.pick_questions(data, ingest.parse_args(["--limit", "2", "--shards", "2",
                                                          "--shard-index", "1"]))
    assert [(o, q["question_id"]) for o, q in rows] == [(2, "q2")]


def test_eval_harness_scripts_pass_ruff():
    """CI runs this in the unit set, so the harness scripts are linted on every PR.

    (Adding the paths to the ruff step in ci.yml needs a token with workflow scope.)
    """
    import shutil
    import subprocess

    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff not installed")
    repo = Path(__file__).resolve().parents[1]
    paths = ["docs/evals/longmemeval/500_run/scripts", "scripts/lme_embed_cache.py",
             "scripts/lme_ingest_tools.py", "scripts/lme_embed_server.py",
             "scripts/lme_embed_client.py", "scripts/lme_embed_parity.py"]
    result = subprocess.run([ruff, "check", *paths], cwd=repo, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
