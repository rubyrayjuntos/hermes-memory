# Sprint 2 — modules visualizer (item V)

**Status:** draft v0.1, 2026-12-04. Design + fixture-backed stub. **Blocked on Sprint 1 item 1** (module manifest loader). Not a claim that v1.2.0 exit criteria are Met.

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
  "source": "fixture",
  "blocked_on": "sprint1-manifest-loader",
  "modules": [
    {
      "name": "core",
      "enabled": true,
      "capability": "vector-recall",
      "row_count": 12,
      "resources": {
        "ram": "not measured yet",
        "vram": "not measured yet",
        "cpu": "not measured yet",
        "disk": "not measured yet"
      },
      "data_exposure": {
        "leaves_machine": "none on the default path",
        "notes": "…"
      }
    },
    {
      "name": "reference_fixture",
      "enabled": false,
      "capability": "reference-module",
      "row_count": null,
      "resources": { "ram": "not measured yet", "vram": "not measured yet", "cpu": "not measured yet", "disk": "not measured yet" },
      "data_exposure": { "leaves_machine": "none", "notes": "fixture module; no rows while disabled" }
    }
  ]
}
```

Rules:

- Field names for `resources` and `data_exposure` come from the manifest contract. The page **quotes** them; it does not invent RAM/VRAM copy in UI code.
- `enabled: false` → the panel for that module is **not rendered** (`row_count` is `null`). Disabling does not delete conversations (lifecycle rule; this page is read-only and does not call disable).
- `source`: `"fixture"` until Sprint 1's `load_manifest()` returns real modules; then `"manifest"` and `blocked_on` is `null`.
- Unknown keys from a future loader are ignored by the page; required keys above are required for a green exit test.

## 5. Fixture vs live

| Phase | Behavior |
|---|---|
| Now (this draft) | Always serve the checked-in fixture (one module on, one off). Proves UI + route shape. |
| After Sprint 1 loader | Prefer live modules from `load_manifest()` + row counts from module-owned tables. Fixture remains available behind `HERMES_MEMORY_MODULES_FIXTURE=1` for tests. |

Row counts for live modules are defined by Sprint 1 (which tables a module owns). Until then, fixture `row_count` values are synthetic and labeled by `source: "fixture"`.

## 6. UI

Modules tab in Graph Explorer:

- List **enabled** modules only as cards/panels.
- Each panel: name, capability, row count, resources lines, data_exposure lines.
- If `source === "fixture"`, show a one-line banner: blocked on Sprint 1 manifest loader — not live install state.
- Disabled modules appear only as a short count in the banner (`N disabled`), not as panels (exit: turning the flag off drops the panel).

## 7. Exit criteria mapping (ROADMAP item V)

| Exit line | How this draft approaches it |
|---|---|
| Fixture with one on / one off shows that split | Fixture payload + UI test / route test |
| Row count for the module that is on | Fixture `row_count` for `core` |
| Resource and data-exposure match manifest, including `not measured yet` | Quoted from fixture / later live manifest |
| Turning the flag off drops the panel; does not delete conversations | Enabled filter only; no DELETE/disable route |
| No production DSN | Read-only `:7890` path; tests use no live prod |

**Not Met for v1.2.0** until the Sprint 1 loader is the `source: "manifest"` path and a level-appropriate artifact is attached.

## 8. Files (this draft PR)

- `docs/superpowers/specs/2026-12-04-sprint2-modules-visualizer-design.md` (this file)
- `src/hermes_memory/module_view.py` — fixture + snapshot helper
- `graph_view.match_route` / `graph_http` / `graph_runtime` — `GET /api/librarian/modules`
- `ui/graph-explorer` Modules tab + rebuilt `docs/graph/explorer`
- Tests for route + fixture shape + enabled-panel filter

## 9. Out of scope

- Implementing `load_manifest()` (Sprint 1)
- Per-module migrate/disable/remove from the UI
- Auth beyond loopback
- Closing `OC-MVP-3` / `OC-MVP-4` (interaction meaning bar); this item is modules visibility only
