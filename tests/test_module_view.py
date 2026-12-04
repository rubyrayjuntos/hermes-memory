"""Sprint 2 modules visualizer — fixture shape and enabled-panel filter."""
from __future__ import annotations

import os

from hermes_memory.graph_view import match_route
from hermes_memory.module_view import (
    enabled_module_panels,
    fixture_modules_snapshot,
    modules_snapshot,
)


def test_modules_route_is_registered():
    assert match_route("GET", "/api/librarian/modules") == ("modules", {})


def test_fixture_has_one_on_one_off_and_quotes_not_measured_yet():
    snap = fixture_modules_snapshot()
    assert snap["source"] == "fixture"
    assert snap["blocked_on"] == "sprint1-manifest-loader"
    modules = snap["modules"]
    assert len(modules) == 2
    on = [m for m in modules if m["enabled"]]
    off = [m for m in modules if not m["enabled"]]
    assert len(on) == 1
    assert len(off) == 1
    assert on[0]["name"] == "core"
    assert on[0]["row_count"] == 12
    assert off[0]["row_count"] is None
    for key in ("ram", "vram", "cpu", "disk"):
        assert on[0]["resources"][key] == "not measured yet"
        assert off[0]["resources"][key] == "not measured yet"


def test_enabled_panels_drop_disabled_modules():
    snap = fixture_modules_snapshot()
    panels = enabled_module_panels(snap)
    assert [p["name"] for p in panels] == ["core"]
    assert all(p["enabled"] for p in panels)


def test_force_fixture_env(monkeypatch):
    monkeypatch.setenv("HERMES_MEMORY_MODULES_FIXTURE", "1")
    snap = modules_snapshot()
    assert snap["source"] == "fixture"
    assert os.environ.get("HERMES_MEMORY_MODULES_FIXTURE") == "1"
