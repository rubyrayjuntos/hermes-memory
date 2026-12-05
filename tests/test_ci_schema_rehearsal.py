"""CI schema rehearsal stays off operator databases and describes real deltas."""

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci_schema_rehearsal.py"


def load():
    spec = importlib.util.spec_from_file_location("ci_schema_rehearsal", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rehearsal():
    return load()


def test_accepts_a_loopback_ci_database(rehearsal):
    target = rehearsal.parse_target("postgres://hermes:pw@127.0.0.1:5432/hermes_ci_migrate")
    assert target.label == "127.0.0.1:5432/hermes_ci_migrate"
    assert target.user == "hermes"
    assert rehearsal.maintenance_dsn(target).endswith("/postgres")
    assert "pw" not in rehearsal.redact("boom " + target.dsn, target)


def test_refuses_operator_ports_and_non_ci_names(rehearsal):
    port = sorted(rehearsal.operator_ports())[0]
    rejected = [
        f"postgres://hermes:pw@127.0.0.1:{port}/hermes_ci_migrate",
        "postgres://hermes:pw@127.0.0.1:5432/postgres",
        "postgres://hermes:pw@10.0.0.5:5432/hermes_ci_migrate",
        "postgres://hermes:pw@127.0.0.1:5432/hermes_ci_migrate?host=/var/run",
        "postgres://hermes:pw@127.0.0.1/hermes_ci_migrate",
        "postgres://hermes:pw@127.0.0.1:5432/hermes_ci_",
    ]
    for dsn in rejected:
        with pytest.raises(ValueError):
            rehearsal.parse_target(dsn)


def test_bad_dsn_exits_2_without_connecting(rehearsal):
    assert rehearsal.main(["from-zero", "--dsn", "postgres://hermes:pw@127.0.0.1:5432/postgres"]) == 2


def test_preflight_reports_added_dropped_and_changed(rehearsal):
    previous = {"V1": "aaa", "V2": "bbb", "V10": "ccc"}
    current = {"V1": "aaa", "V2": "ddd", "V11": "eee"}
    report = rehearsal.preflight(previous, current)
    assert report.added == ["V11"]
    assert report.dropped == ["V10"]
    assert report.changed == ["V2"]
    assert report.ok is False
    same = rehearsal.preflight(previous, dict(previous))
    assert same.ok is True
    assert same.added == []


def test_checksums_match_migrate_py_and_reject_duplicates(rehearsal, tmp_path):
    migrations = tmp_path / "sql"
    migrations.mkdir()
    body = b"SELECT 1;\n"
    (migrations / "V2__b.sql").write_bytes(body)
    (migrations / "V10__a.sql").write_bytes(b"SELECT 2;\n")
    found = rehearsal.migration_checksums(migrations)
    assert set(found) == {"V2", "V10"}
    assert found["V2"] == hashlib.sha256(body).hexdigest()
    (migrations / "V2__other.sql").write_text("SELECT 3;\n")
    with pytest.raises(RuntimeError):
        rehearsal.migration_checksums(migrations)


def test_export_tag_roundtrip_and_rejects_a_bad_name(rehearsal, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    migrations = repo / "sql" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "V1__one.sql").write_text("SELECT 1;\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test",
         "-c", "commit.gpgsign=false", "commit", "-m", "snapshot"],
        check=True, capture_output=True,
    )
    subprocess.run(["git", "-C", str(repo), "tag", "v9.9.9"], check=True, capture_output=True)
    dest = tmp_path / "out"
    rehearsal.export_tag(repo, "v9.9.9", dest)
    assert (dest / "sql" / "migrations" / "V1__one.sql").read_text() == "SELECT 1;\n"
    with pytest.raises(ValueError):
        rehearsal.export_tag(repo, "v1.0.1;touch", tmp_path / "nope")
    with pytest.raises(ValueError):
        rehearsal.require_container("hermes_pg_schema && true")


def test_container_name_allow_list(rehearsal):
    assert rehearsal.require_container("hermes_pg_schema") == "hermes_pg_schema"
    with pytest.raises(ValueError):
        rehearsal.require_container("-hermes_pg_schema")


def test_hot_path_index_check_names_what_is_missing(rehearsal):
    rows = [(schema, table, index)
            for (schema, table), names in rehearsal.HOT_PATH_INDEXES.items() for index in names]
    assert rehearsal.missing_hot_path_indexes(rows) == []
    partial = [r for r in rows if r[2] not in ("idx_turn_vid", "idx_next_start")]
    assert rehearsal.missing_hot_path_indexes(partial) == [
        "hermes_knowledge.NEXT.idx_next_start", "hermes_knowledge.Turn.idx_turn_vid"]


def test_hot_path_indexes_are_checked_after_from_zero_and_upgrade(rehearsal):
    import inspect

    assert "assert_hot_path_indexes(target)" in inspect.getsource(rehearsal.from_zero)
    assert inspect.getsource(rehearsal.upgrade_rollback).count("assert_hot_path_indexes(target)") == 2


def test_hot_path_list_matches_the_integration_test():
    import importlib.util as iu

    spec = iu.spec_from_file_location(
        "hot_path_it", Path(__file__).parent / "integration" / "test_hot_path_indexes.py")
    mod = iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rehearsal = load()
    assert {k: set(v) for k, v in rehearsal.HOT_PATH_INDEXES.items()} == mod.HOT_INDEXES
