# Documentation map

Start at the repo [README](../README.md) (Quick start). The public plan is
[ROADMAP.md](../ROADMAP.md). Human how-tos live on the
[GitHub wiki](https://github.com/rubyrayjuntos/hermes-memory/wiki). Binding
status lives only in the files below — not on the wiki, not in archived sprint plans.

| I want… | Go here |
|---------|---------|
| To install and seed a few facts | [README Quick start](../README.md#Quick-Start) |
| The public plan (sprints, flags, what is off) | [ROADMAP.md](../ROADMAP.md) |
| The seven principles | [PRINCIPLES.md](../PRINCIPLES.md) |
| How to contribute | [CONTRIBUTING.md](../CONTRIBUTING.md) |
| How to add a module | [contributing/adding-a-module.md](contributing/adding-a-module.md) |
| What a module declares | [module manifest contract](superpowers/specs/2026-12-04-module-manifest-contract.md) |
| Sprint 2 modules page (fixture until Sprint 1 loader) | [modules visualizer](superpowers/specs/2026-12-04-sprint2-modules-visualizer-design.md) |
| Tiered-injection measurements | [evals/README.md](evals/README.md) |
| Accessibility and efficiency (plan; not measured yet) | [evals/accessibility-and-efficiency.md](evals/accessibility-and-efficiency.md) |
| To know what the machine *is* | [HERMES_MEMORY_SPEC.md](specs/HERMES_MEMORY_SPEC.md) §2–4 (NOW). Do not quote §6 as current `main`. |
| To know if a release row is Open or Met | [RELEASE_CRITERIA.md](../RELEASE_CRITERIA.md) **only** |
| To know what evidence “done” needs | [DEFINITION_OF_DONE.md](../DEFINITION_OF_DONE.md) (pane = level 6 + artifact) |
| To avoid restating a verified-wrong claim | [CORRECTIONS.md](CORRECTIONS.md) |
| Pane hover / click / funnel rules | [PANE_INTERACTION_SPEC.md](PANE_INTERACTION_SPEC.md) |
| The live inspector | Browser pages, still served by `graph_http.py`: claims explorer at `http://127.0.0.1:7890/api/librarian/explorer`, and `http://127.0.0.1:7890/api/librarian/pane` (`docs/graph/fountain.html`). The in-Hermes Graph page is experimental and off by default (`hermes.graphExplorerExperimental` in localStorage). Neither page is on the answer path. |
| AGE / Cypher gotchas | [age-quirks.md](age-quirks.md) |
| Agent conventions | [AGENTS.md](../AGENTS.md) |

**Two databases on purpose.** Documents clone: `:5450` / `hermes_memory`.
Installed pin: `:5452` / `hermes_memory_installed` (`hermes-memory-install`).
Missing `HYBRID_AGE_DSN` after dotenv **raises** (`load_config`).

**Live C–F vs leftover ABOUT.** Conversation nouns/passports/mentions:
`python scripts/replay_conversation_manifold.py --live`.
`hermes-memory-backfill-about` is leftover Concept/ABOUT only (old name exits 2).

## Documentation Layers

### 1. Living Specifications & Governance (Authoritative)
- [HERMES_MEMORY_SPEC.md](specs/HERMES_MEMORY_SPEC.md) — Governing specification & NOW contracts.
- [RELEASE_CRITERIA.md](../RELEASE_CRITERIA.md) — The destination criteria and MVP/PROD track gates.
- [DEFINITION_OF_DONE.md](../DEFINITION_OF_DONE.md) — Evidence levels required for any "done" claim.
- [CORRECTIONS.md](CORRECTIONS.md) — Verified negative constraints.
- [PANE_INTERACTION_SPEC.md](PANE_INTERACTION_SPEC.md) — Live inspector interface contract.
- [age-quirks.md](age-quirks.md) — Apache AGE Cypher execution invariants.

### 2. Evidence & Verification
- `docs/reports/` — Dated evidence artifacts (Level 6 evidence for DoD). A report is not a Met flip unless `RELEASE_CRITERIA.md` says so.

### 3. Archived & Historical Documents (Non-Authoritative)
Archived documents are kept in [`docs/archive/`](archive/README.md) for historical context and auditability:
- [`docs/archive/plans/`](archive/plans/README.md) — Sprint scratch. `board.md` / `sprint-v02.md` “v0.2 production-ready” is **not** current.
- [`docs/archive/research/`](archive/research/README.md) — Research swarm briefs (some findings were disproven).
- [`docs/archive/superseded/`](archive/superseded/README.md) — Superseded specs (`architecture.md`, `persistent-memory-spec.md`).
- `docs/superpowers/` — Working session notes from the Superpowers planning skill.
- `docs/pane-prototype.html`, `docs/hermes_librarian_traversal_expansion_simulator.html`, `docs/dashboard/`, `docs/graph/3d.html` — Prototypes / legacy demos. The claims page served in a browser is Graph Explorer (`ui/graph-explorer`, built to `docs/graph/explorer/`). The pane route still serves `fountain.html`. The in-Hermes Graph embed is experimental and off until `hermes.graphExplorerExperimental` is set.

The sentences below repeat the criteria table's snapshot at `58e2662` (2026-09-08). Re-check [`RELEASE_CRITERIA.md`](../RELEASE_CRITERIA.md) before treating a row as closed. They are not a fresh audit of v1.0.1.

MVP still **Open** on that snapshot (do not wiki-copy as done): `OC-MVP-3` (session meaning),
`OC-MVP-4` (interaction spec §§1–3; current source needs a fresh level-6
demonstration). The agreed Beta entry bar is in
[`RELEASE_CRITERIA.md`](../RELEASE_CRITERIA.md).
Delivery fail-loud / ingest stamps landed on `main`; honesty rows `OC-MVP-1`/`OC-MVP-2` are Met in the criteria table, not in this file.
