"""Sprint 2 modules visualizer: the snapshot is read from the module manifest.

ROADMAP item V exit: a fixture manifest with one module on and one off shows
that split, a row count for the module that is on, and the resources and
data-exposure lines quoted from the manifest (including ``not measured yet``).
Turning the flag off drops the panel. Nothing here deletes or writes rows.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from hermes_memory.graph_view import match_route
from hermes_memory.module_manifest import ModuleDeclaration
from hermes_memory.module_view import (
    enabled_module_panels,
    fixture_modules_snapshot,
    modules_snapshot,
)

REPO = Path(__file__).resolve().parents[1]


def _manifest(name: str, *, enabled: bool, table: str, ram: str = "not measured yet",
              leaves: str = "none", notes: str = "Bytes sent are not measured yet.") -> dict:
    loaded = yaml.safe_load((REPO / "modules" / "reference" / "manifest.yaml").read_text())
    loaded["name"] = name
    loaded["enabled"] = enabled
    loaded["table"] = table
    loaded["resources"]["ram"] = ram
    loaded["data_exposure"]["leaves_machine"] = leaves
    loaded["data_exposure"]["notes"] = notes
    loaded["lifecycle"]["migrate"] = f"modules/{name}/migrations/V1__{table}.sql"
    return loaded


def _write_root(tmp_path: Path, *manifests: dict) -> Path:
    for loaded in manifests:
        module_dir = tmp_path / "modules" / loaded["name"]
        module_dir.mkdir(parents=True)
        (module_dir / "manifest.yaml").write_text(yaml.safe_dump(loaded, sort_keys=False))
    return tmp_path


def _two_module_root(tmp_path: Path, *, alpha_enabled: bool = True) -> Path:
    return _write_root(
        tmp_path,
        _manifest("alpha", enabled=alpha_enabled, table="alpha_note", ram="about 40 MB (docs/evals/x.json)",
                  leaves="none", notes="Alpha stays on the machine."),
        _manifest("beta", enabled=False, table="beta_note"),
    )


def test_modules_route_is_registered():
    assert match_route("GET", "/api/librarian/modules") == ("modules", {})


def test_snapshot_source_is_manifest_and_has_no_blocked_marker(tmp_path):
    snap = modules_snapshot(root=_two_module_root(tmp_path))
    assert snap["source"] == "manifest"
    assert "blocked_on" not in snap
    assert snap["errors"] == []


def test_one_on_one_off_split_and_row_count_for_the_enabled_module(tmp_path):
    asked: list[str] = []

    def counter(module: ModuleDeclaration) -> int | None:
        asked.append(module.name)
        return 7

    snap = modules_snapshot(root=_two_module_root(tmp_path), row_counter=counter)
    by_name = {m["name"]: m for m in snap["modules"]}
    assert set(by_name) == {"alpha", "beta"}
    assert by_name["alpha"]["enabled"] is True
    assert by_name["beta"]["enabled"] is False
    assert by_name["alpha"]["row_count"] == 7
    assert by_name["beta"]["row_count"] is None
    # A disabled module's table is never queried.
    assert asked == ["alpha"]
    assert by_name["alpha"]["table"] == "alpha_note"
    assert by_name["alpha"]["row_count_scope"] == "all owners"


def test_resources_and_data_exposure_are_quoted_from_the_manifest(tmp_path):
    snap = modules_snapshot(root=_two_module_root(tmp_path))
    by_name = {m["name"]: m for m in snap["modules"]}
    alpha = by_name["alpha"]
    assert alpha["resources"] == {
        "ram": "about 40 MB (docs/evals/x.json)",
        "vram": "not measured yet",
        "cpu": "not measured yet",
        "disk": "not measured yet",
    }
    assert alpha["data_exposure"] == {
        "leaves_machine": "none",
        "notes": "Alpha stays on the machine.",
    }
    assert by_name["beta"]["resources"]["ram"] == "not measured yet"
    assert by_name["beta"]["data_exposure"]["notes"] == "Bytes sent are not measured yet."


def test_without_a_counter_row_count_is_not_measured(tmp_path):
    snap = modules_snapshot(root=_two_module_root(tmp_path))
    alpha = next(m for m in snap["modules"] if m["name"] == "alpha")
    assert alpha["row_count"] is None
    assert alpha["row_count_note"] == "not measured yet"


def test_enabled_module_with_missing_table_reports_drift_not_zero(tmp_path):
    snap = modules_snapshot(root=_two_module_root(tmp_path), row_counter=lambda module: None)
    alpha = next(m for m in snap["modules"] if m["name"] == "alpha")
    assert alpha["row_count"] is None
    assert alpha["row_count_note"] == "drift: table alpha_note is missing"


def test_counter_failure_does_not_take_the_page_down(tmp_path):
    def broken(module: ModuleDeclaration) -> int | None:
        raise RuntimeError("connection reset")

    snap = modules_snapshot(root=_two_module_root(tmp_path), row_counter=broken)
    alpha = next(m for m in snap["modules"] if m["name"] == "alpha")
    assert alpha["row_count"] is None
    assert alpha["row_count_note"] == "count failed"
    assert "connection reset" not in str(snap)


def test_turning_the_flag_off_drops_the_panel(tmp_path):
    on = modules_snapshot(root=_two_module_root(tmp_path / "on"), row_counter=lambda m: 3)
    off = modules_snapshot(root=_two_module_root(tmp_path / "off", alpha_enabled=False),
                           row_counter=lambda m: 3)
    assert [p["name"] for p in enabled_module_panels(on)] == ["alpha"]
    assert enabled_module_panels(off) == []
    assert {m["name"] for m in off["modules"]} == {"alpha", "beta"}


def test_invalid_manifest_reports_errors_without_fixture_numbers(tmp_path):
    bad = _manifest("alpha", enabled=True, table="alpha_note")
    bad["surprise"] = 1
    snap = modules_snapshot(root=_write_root(tmp_path, bad))
    assert snap["source"] == "manifest"
    assert snap["modules"] == []
    assert snap["errors"] and "surprise" in " ".join(snap["errors"])


def test_repo_manifest_lists_reference_module_off():
    snap = modules_snapshot(root=REPO)
    assert snap["errors"] == []
    reference = next(m for m in snap["modules"] if m["name"] == "reference")
    assert reference["enabled"] is False
    assert reference["row_count"] is None
    assert reference["resources"]["ram"] == "not measured yet"
    assert enabled_module_panels(snap) == []


def test_fixture_env_still_serves_labelled_fixture(monkeypatch):
    monkeypatch.setenv("HERMES_MEMORY_MODULES_FIXTURE", "1")
    snap = modules_snapshot()
    assert snap["source"] == "fixture"
    assert "blocked_on" not in snap
    assert snap == fixture_modules_snapshot()
    on = [m for m in snap["modules"] if m["enabled"]]
    off = [m for m in snap["modules"] if not m["enabled"]]
    assert len(on) == 1 and len(off) == 1


def test_runtime_modules_counts_only_enabled_tables_through_its_pool(monkeypatch, tmp_path):
    import asyncio

    from hermes_memory import graph_runtime, module_view

    root = _two_module_root(tmp_path)
    real = module_view.load_manifest
    monkeypatch.setattr(module_view, "load_manifest", lambda r=None: real(root))
    queries: list[tuple] = []

    class Conn:
        async def fetchval(self, query, *args):
            queries.append((query, args))
            return "alpha_note" if "to_regclass" in query else 5

    class Acquire:
        async def __aenter__(self):
            return Conn()

        async def __aexit__(self, *exc):
            return False

    class Pool:
        def acquire(self):
            return Acquire()

    class Loop:
        def call(self, coro, timeout=30.0):
            return asyncio.run(coro)

    rt = object.__new__(graph_runtime.Runtime)
    rt.pool = None
    rt.loop = Loop()
    no_pool = rt.modules()
    assert next(m for m in no_pool["modules"] if m["name"] == "alpha")["row_count"] is None

    rt.pool = Pool()
    snap = rt.modules()
    alpha = next(m for m in snap["modules"] if m["name"] == "alpha")
    assert alpha["row_count"] == 5
    assert all("beta_note" not in q[0] and "beta_note" not in str(q[1]) for q in queries)
    assert all(q[0].lstrip().upper().startswith("SELECT") for q in queries)


def test_count_sql_rejects_unsafe_table_names():
    import pytest

    from hermes_memory.module_view import module_count_sql

    assert module_count_sql("reference_note") == 'SELECT count(*)::bigint FROM public."reference_note"'
    for bad in ("", 'x"; drop table conversations; --', "Upper", "1abc", "a-b"):
        with pytest.raises(ValueError):
            module_count_sql(bad)
