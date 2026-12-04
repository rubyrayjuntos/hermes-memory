"""Read-only modules snapshot for the Sprint 2 visualizer.

Until Sprint 1 replaces ``load_manifest()`` with a real loader, this serves a
checked-in fixture: one module on, one off. The page quotes ``resources`` and
``data_exposure`` from that payload and does not invent them.
"""
from __future__ import annotations

import os
from typing import Any

from .librarian_install import ManifestModule, load_manifest

# Synthetic fixture counts — not a live DB measurement. Labeled by source=fixture.
_FIXTURE_MODULES: tuple[dict[str, Any], ...] = (
    {
        "name": "core",
        "enabled": True,
        "capability": "vector-recall",
        "row_count": 12,
        "resources": {
            "ram": "not measured yet",
            "vram": "not measured yet",
            "cpu": "not measured yet",
            "disk": "not measured yet",
        },
        "data_exposure": {
            "leaves_machine": "none on the default path",
            "notes": (
                "In-process embeddings and rules stay on the machine. "
                "Opt-in HYBRID_AGE_EMBED_URL or HYBRID_AGE_EXTRACT_URL sends "
                "text to that URL. Bytes sent off the machine are not measured yet."
            ),
        },
    },
    {
        "name": "reference_fixture",
        "enabled": False,
        "capability": "reference-module",
        "row_count": None,
        "resources": {
            "ram": "not measured yet",
            "vram": "not measured yet",
            "cpu": "not measured yet",
            "disk": "not measured yet",
        },
        "data_exposure": {
            "leaves_machine": "none",
            "notes": "Sprint 1 reference module; no rows while disabled.",
        },
    },
)

_NOT_MEASURED = "not measured yet"


def _force_fixture() -> bool:
    return os.environ.get("HERMES_MEMORY_MODULES_FIXTURE", "").strip() in {
        "1",
        "true",
        "yes",
    }


def fixture_modules_snapshot() -> dict[str, Any]:
    """Checked-in Sprint 2 fixture (one on, one off)."""
    return {
        "source": "fixture",
        "blocked_on": "sprint1-manifest-loader",
        "modules": [dict(m) for m in _FIXTURE_MODULES],
    }


def _live_module_payload(mod: ManifestModule) -> dict[str, Any]:
    """Map today's ManifestModule (name/enabled) into the visualizer shape.

    Sprint 1 will enrich ManifestModule; until then live rows carry
    ``not measured yet`` for resources / data_exposure and null row_count.
    """
    return {
        "name": mod.name,
        "enabled": bool(mod.enabled),
        "capability": "not measured yet",
        "row_count": None if not mod.enabled else None,
        "resources": {
            "ram": _NOT_MEASURED,
            "vram": _NOT_MEASURED,
            "cpu": _NOT_MEASURED,
            "disk": _NOT_MEASURED,
        },
        "data_exposure": {
            "leaves_machine": _NOT_MEASURED,
            "notes": _NOT_MEASURED,
        },
    }


def modules_snapshot() -> dict[str, Any]:
    """Prefer a live manifest when it reports modules; else the fixture.

    Set ``HERMES_MEMORY_MODULES_FIXTURE=1`` to force the fixture (tests).
    """
    if _force_fixture():
        return fixture_modules_snapshot()
    try:
        manifest = load_manifest()
        live = tuple(manifest.modules())
    except Exception:  # noqa: BLE001 — visualizer stays up on loader errors
        return fixture_modules_snapshot()
    if not live:
        return fixture_modules_snapshot()
    return {
        "source": "manifest",
        "blocked_on": None,
        "modules": [_live_module_payload(m) for m in live],
    }


def enabled_module_panels(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Panels the UI may render: enabled modules only."""
    modules = snapshot.get("modules") or []
    return [m for m in modules if m.get("enabled")]
