"""Read-only modules snapshot for the Sprint 2 visualizer (ROADMAP item V).

The page reads ``modules/*/manifest.yaml`` through the Sprint 1 loader
(:func:`hermes_memory.module_manifest.load_manifest`). ``resources`` and
``data_exposure`` are quoted from each manifest as written, including
``not measured yet``. Row counts come from the module's own ``table`` and
only for modules that are on. Nothing here writes, disables, or deletes.

``HERMES_MEMORY_MODULES_FIXTURE=1`` serves a labelled fixture (one module on,
one off) for UI work without a manifest or a database.
"""
from __future__ import annotations

import logging
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Optional

from .module_manifest import ManifestError, ModuleDeclaration, load_manifest

log = logging.getLogger(__name__)

NOT_MEASURED = "not measured yet"
ROW_COUNT_SCOPE = "all owners"

# Returns the row count for a module's table, or None when the table is absent.
RowCounter = Callable[[ModuleDeclaration], Optional[int]]

# Synthetic fixture: not a live measurement. Labelled by source="fixture".
_FIXTURE_MODULES: tuple[dict[str, Any], ...] = (
    {
        "name": "fixture-on",
        "enabled": True,
        "slot": "background",
        "capability": "fixture",
        "table": "fixture_on_note",
        "row_count": 12,
        "row_count_scope": ROW_COUNT_SCOPE,
        "row_count_note": "synthetic fixture count",
        "resources": {"ram": NOT_MEASURED, "vram": NOT_MEASURED, "cpu": NOT_MEASURED, "disk": NOT_MEASURED},
        "external_inference": {"uses": "no", "which": "none"},
        "data_exposure": {"leaves_machine": "none", "notes": "Fixture module. Bytes sent are not measured yet."},
    },
    {
        "name": "fixture-off",
        "enabled": False,
        "slot": "background",
        "capability": "fixture",
        "table": "fixture_off_note",
        "row_count": None,
        "row_count_scope": ROW_COUNT_SCOPE,
        "row_count_note": "module is off",
        "resources": {"ram": NOT_MEASURED, "vram": NOT_MEASURED, "cpu": NOT_MEASURED, "disk": NOT_MEASURED},
        "external_inference": {"uses": "no", "which": "none"},
        "data_exposure": {"leaves_machine": "none", "notes": "Fixture module; no rows while disabled."},
    },
)


def _force_fixture() -> bool:
    return os.environ.get("HERMES_MEMORY_MODULES_FIXTURE", "").strip().lower() in {"1", "true", "yes"}


def fixture_modules_snapshot() -> dict[str, Any]:
    """Labelled fixture (one on, one off). Not live install state."""
    return {
        "source": "fixture",
        "errors": [],
        "modules": [dict(m) for m in _FIXTURE_MODULES],
    }


def _row_count(module: ModuleDeclaration, row_counter: RowCounter | None) -> tuple[int | None, str]:
    if not module.enabled:
        return None, "module is off"
    if row_counter is None:
        return None, NOT_MEASURED
    try:
        count = row_counter(module)
    except Exception:  # noqa: BLE001 - a broken count must not take the page down
        log.warning("module row count failed for %s", module.name, exc_info=True)
        return None, "count failed"
    if count is None:
        return None, f"drift: table {module.table} is missing"
    return int(count), "rows in the module table"


def module_payload(module: ModuleDeclaration, row_counter: RowCounter | None = None) -> dict[str, Any]:
    """Visualizer shape for one manifest module. Text fields are quoted, not rewritten."""
    row_count, note = _row_count(module, row_counter)
    return {
        "name": module.name,
        "enabled": bool(module.enabled),
        "slot": module.slot,
        "capability": module.capability,
        "table": module.table,
        "row_count": row_count,
        "row_count_scope": ROW_COUNT_SCOPE,
        "row_count_note": note,
        "resources": asdict(module.resources),
        "external_inference": asdict(module.external_inference),
        "data_exposure": asdict(module.data_exposure),
    }


def modules_snapshot(
    *,
    root: Path | None = None,
    row_counter: RowCounter | None = None,
) -> dict[str, Any]:
    """Modules from the manifest, with row counts for enabled modules.

    ``root`` is the directory holding ``modules/`` (the repo or the bundled
    wheel copy when omitted). A manifest that fails validation returns its
    errors and no modules. It never falls back to fixture numbers.
    """
    if _force_fixture():
        return fixture_modules_snapshot()
    try:
        manifest = load_manifest(root)
    except ManifestError as exc:
        return {"source": "manifest", "errors": list(exc.errors), "modules": []}
    return {
        "source": "manifest",
        "errors": [],
        "modules": [module_payload(m, row_counter) for m in manifest.modules()],
    }


def module_count_sql(table: str) -> str:
    """Count query for a manifest table name. The loader already restricts names
    to ``[a-z_][a-z0-9_]*``; this re-checks before quoting the identifier."""
    if not table or not all(c.islower() or c.isdigit() or c == "_" for c in table) or table[0].isdigit():
        raise ValueError("invalid module table name")
    return f'SELECT count(*)::bigint FROM public."{table}"'


async def acount_module_rows(conn: Any, module: ModuleDeclaration) -> int | None:
    """Read-only row count on an asyncpg connection. ``None`` when the table is absent."""
    present = await conn.fetchval("SELECT to_regclass($1)", f"public.{module.table}")
    if present is None:
        return None
    value = await conn.fetchval(module_count_sql(module.table))
    return int(value or 0)


def enabled_module_panels(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Panels the UI may render: enabled modules only."""
    modules = snapshot.get("modules") or []
    return [m for m in modules if m.get("enabled")]
