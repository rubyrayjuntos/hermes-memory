# Sprint 2 — modules visualizer (item V)

**Status:** v0.2, 2026-12-04. Reads the Sprint 1 module manifest (#146). `source: "manifest"`. Exit tests: `tests/test_module_view.py` (unit) and `tests/test_module_view_rows.py` (integration, throwaway `modules_view_eval`). v1.2.0 exit is claimed only once this PR merges with green CI.

**Builds on:** [module manifest contract](2026-12-04-module-manifest-contract.md), ROADMAP item V, Sprint 0 page decision (`GRAPH_EXPLORER_EXPERIMENTAL` default off; browser inspector at `:7890` is the working transport).

**Not this file:** a new 3D explorer; Hermes `@url` embed bypass; docs-as-memory graph; mutating enable/disable from the page (read-only).

## 1. Problem

Operators cannot see which optional memory modules are on, how many rows those modules wrote, or the module's own `resources` / `data_exposure` text. Sprint 0 made the in-Hermes Graph page safe (experimental, off). Sprint 2 fills one page of truth for modules — after the Sprint 1 loader exists.

## 2. Transport (Sprint 0 decision, fixed)

| Surface | Role |
|---|---|
| Browser `http://127.0.0.1:7890/api/librarian/explorer` | Primary. Same loopback inspector Hermes already tells users to open in a browser. |
| In-Hermes Graph Explorer desktop plugin | Stays experimental / opt-in. This item does not change that policy and does not fetch loopback from inside Hermes by default. |

No model call. No production DSN. No write routes.

## 3. Approaches considered

| Approach | Pros | Cons |
|---|---|---|
| **A. Panel inside Graph Explorer SPA** (chosen) | One inspector; reuses owners/snapshot shell; already served from `:7890` | Couples to explorer rebuild |
| B. Separate fountain/pane HTML page | Isolated | Second UI surface; fountain is the older honesty pane, not the active explorer |
| C. Desktop-plugin-only page | Visible in Hermes | Blocked by URL guard unless experimental; wrong primary transport |

**Choice: A.** Add a Modules tab/panel to `ui/graph-explorer`, backed by `GET /api/librarian/modules`.

## 4. API contract

`GET /api/librarian/modules` → JSON:

```json
{
  "source": "manifest",
  "errors": [],
  "modules": [
    {
      "name": "reference",
      "enabled": false,
      "slot": "background",
      "capability": "reference-note",
      "table": "reference_note",
      "row_count": null,
      "row_count_scope": "all owners",
      "row_count_note": "module is off",
      "resources": { "ram": "not measured yet", "vram": "not measured yet", "cpu": "not measured yet", "disk": "not measured yet" },
      "external_inference": { "uses": "no", "which": "none" },
      "data_exposure": { "leaves_machine": "none", "notes": "This module does not send text off the machine. Bytes sent are not measured yet." }
    }
  ]
}
```

That is the payload for the repository's one module today (`modules/reference/manifest.yaml`, off).

Rules:

- `resources`, `external_inference`, and `data_exposure` are copied from the manifest dataclasses (`hermes_memory.module_manifest`). The page **quotes** them and does not invent RAM/VRAM copy in UI code.
- `row_count` is set only for an enabled module: `count(*)` on the manifest `table`, read-only, through the runtime pool. It counts every owner's rows (`row_count_scope: "all owners"`). Notes: `module is off`, `not measured yet` (no database, e.g. before the runtime is up), `drift: table <t> is missing` (on, table absent), `count failed` (query error; the error text is logged, not returned).
- `enabled: false` → no panel. Disabling does not delete conversations. The page is read-only and has no disable route.
- A manifest that fails validation returns `errors` (the loader's messages) and `modules: []`. It does not fall back to fixture numbers.
- Unknown keys from a future loader are ignored by the page.

## 5. Fixture

`HERMES_MEMORY_MODULES_FIXTURE=1` serves a labelled fixture (`source: "fixture"`, one module on with a synthetic count, one off) for UI work without a manifest or a database. The page shows a "Fixture data — not live install state" banner for it.

## 6. UI

Modules tab in Graph Explorer:

- List **enabled** modules only as cards/panels.
- Each panel: name, capability, row count, resources lines, data_exposure lines.
- If `source === "fixture"`, show a one-line banner: blocked on Sprint 1 manifest loader — not live install state.
- Disabled modules appear only as a short count in the banner (`N disabled`), not as panels (exit: turning the flag off drops the panel).

## 7. Exit criteria mapping (ROADMAP item V)

| Exit line | Evidence |
|---|---|
| Fixture manifest with one on / one off shows that split | `test_one_on_one_off_split_and_row_count_for_the_enabled_module` (tmp `modules/` with two manifests) |
| Row count for the module that is on | Same unit test (stub counter); `test_module_view_rows.py` counts 2 real `reference_note` rows on `modules_view_eval` |
| Resource and data-exposure match manifest, including `not measured yet` | `test_resources_and_data_exposure_are_quoted_from_the_manifest`; integration test compares against `load_manifest()` |
| Turning the flag off drops the panel; does not delete conversations | `test_turning_the_flag_off_drops_the_panel`; integration test asserts `conversation_count` is unchanged after the flag goes off |
| No production DSN | Tests use tmp manifests or the throwaway `modules_view_eval` database; ports 5450 and 5452 are refused |

## 8. Files

- `src/hermes_memory/module_view.py` — manifest snapshot, row-count helpers, fixture
- `graph_view.match_route` / `graph_http` / `graph_runtime` — `GET /api/librarian/modules`
- `ui/graph-explorer` Modules tab + rebuilt `docs/graph/explorer`
- `tests/test_module_view.py`, `tests/test_module_view_rows.py`

## 9. Out of scope

- Owner-scoped module row counts (needs an owner column contract for module tables)
- Per-module migrate/disable/remove from the UI
- Auth beyond loopback
- Closing `OC-MVP-3` / `OC-MVP-4` (interaction meaning bar); this item is modules visibility only
