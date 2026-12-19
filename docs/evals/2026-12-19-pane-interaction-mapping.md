# Pane interaction mapping — spec §§1–3 vs Graph Explorer

- Date: 2026-12-19
- Deliverable: #260 (OC-MVP-4), Task #273, criteria issue #304
- Candidate: main `40a0068`
- Spec: `docs/PANE_INTERACTION_SPEC.md` §§1–3 (binding, 2026-09-07)
- Implementation examined: `ui/graph-explorer/src/App.tsx` (single-file app),
  built assets `docs/graph/explorer/assets/index-CnCU9mUC.js`, and the
  backend payload packers in `src/hermes_librarian/graph_view.py` /
  `graph_runtime.py` that the Explorer does or does not consume.
- Method: static code mapping only. This is not level-6 evidence; see the
  final section for what a human observer still must do.

## Headline finding

The spec describes a **noun / semantic_edge** pane. The Graph Explorer is an
**entity / claim** inspector (snapshot from
`/api/librarian/explorer/snapshot`, `App.tsx` types `Entity`/`Claim`).
The backend already implements most of §§1–3 as payload packers for the
older pane API — `pack_neighborhood`, `pack_retrieval_funnel`, and the
exact empty-state strings in `graph_view.py:505-523` — but the Explorer UI
does not call the neighborhood/search endpoints and re-derives its own
client-side approximations. So several requirements are **implemented in
the backend, missing in the Explorer**, and one Explorer feature (query
playground scoring) actively violates the spec's governing rule.

## §1 Hover — identity only, no query

| Requirement | Verdict | Evidence |
|---|---|---|
| Node hover: label, type, degree from loaded graph, no round-trip | **Partial** | `handleHover` (`App.tsx:595-603`) + tooltip (`App.tsx:973-979`) show name, type, and *grounded claim count* (`groundedCountFor`, `App.tsx:427`), not degree (edges touching node). Degree exists as `claimCountFor` (`App.tsx:426`) and is shown on the node itself (`App.tsx:941,966`), but the hover substitutes a different number. No network call on hover: compliant. |
| Edge hover in search: magnitude, decay, beam_score components from debug payload | **Missing** | Edges (`App.tsx:904-922`) have no hover handler at all; only verb text is rendered. No `beam_score`/`decay`/`magnitude` anywhere in `App.tsx`. |
| Edge hover outside search: exact "Score only available…" message | **Missing in Explorer** (implemented in backend) | String exists as `SCORE_ONLY_IN_SEARCH` (`graph_view.py:520-523`) but is absent from the built Explorer bundle (grep: only "grounded · click select" present). |
| Never compute/estimate a score outside search | **Violated elsewhere** | Query playground computes a client-side token-match `score` (`App.tsx:573-578`) and ranks "Vector-only" vs "Hybrid" picks from it (`App.tsx:579-586`), labeled only as "Client-side preview over the loaded snapshot — not the live packer" (`App.tsx:1175-1177`). This is local recomputation of relevance, which the governing rule forbids presenting as search behavior. |

## §2 Click a node — 1-hop expansion with provenance

| Requirement | Verdict | Evidence |
|---|---|---|
| Identity on click | **Implemented** (entity analogue) | Click selects entity (`App.tsx:947`); detail panel shows name, type, id, aliases (`App.tsx:1433-1460`). |
| 1-hop neighbors: every mentions edge, neighbor label, magnitude, provenance_turns | **Partial / divergent model** | Explorer shows claims touching the entity (verb, date, span_id; `App.tsx:1490-1508`) from the preloaded snapshot — no click fetch, no `magnitude`, no `provenance_turns`. Backend `pack_neighborhood` (`graph_view.py:583-645`) implements the spec exactly (neighbor label/type/magnitude/provenance_turns/excerpts) and is wired in `graph_runtime.py:1012`, but the Explorer never calls it. Traversal highlight is grounded+current claims only (`App.tsx:440-443,882`), so ungrounded/retracted neighbors are invisible in the graph view. |
| Embedding provenance embed_model/embed_dim; NULL → exact pre-V10 message; no raw vectors | **Partial** | Claim detail shows `fact_vec present/null · embed_model` (`App.tsx:1368`); entity shows `name_vec` presence only (`App.tsx:1442`). No `embed_dim`, no unstamped reason text in UI. Backend has `EMBED_UNSTAMPED` exact string and `embed_stamps_from_turns` (`graph_view.py:505-508,562-581`), unused by Explorer. Raw vectors are not rendered: compliant. |
| Readable turn excerpts via provenance | **Partial** | Span excerpt shown for a selected claim (`App.tsx:1371-1387`) and passport excerpts per entity (`App.tsx:1470-1482`), sourced from snapshot spans. Not per-neighbor-edge excerpts as spec'd; requires drilling into a claim. |
| Empty state: zero edges → "No connections yet…" | **Missing in Explorer** | Entity with no claims renders "Claims · 0" with an empty list (`App.tsx:1485-1508`); no stated reason. Exact string exists backend-side (`graph_view.py:509-511`, emitted by `pack_neighborhood` when `edges` empty). |
| Empty state: provenance turn unavailable | **Missing in Explorer** | Missing span renders "no excerpt loaded" (`App.tsx:1477`) / "(empty)" (`App.tsx:1383`), not the spec'd sourced reason. Backend: `TURN_UNAVAILABLE` (`graph_view.py:512-514`). |
| Empty state: drain_status graph_degraded | **Missing in Explorer** | `drain_status` is displayed raw in span header (`App.tsx:1379`) but never translated into the spec'd warning. Backend: `TURN_GRAPH_DEGRADED` (`graph_view.py:515-517`). |
| Empty state: unpassported V9 turn → RQ-PROD-2 reason | **Missing in Explorer** | No unpassported handling in `App.tsx`. Backend: `TURN_UNPASSPORTED` (`graph_view.py:518-520`), threaded via `unpassported_ids` in `pack_neighborhood`. |
| Re-center on neighbor click (multi-hop browsing) | **Implemented** (analogue) | Clicking any node re-selects it and recomputes traversal (`App.tsx:947`, `traversal` memo `App.tsx:487-503`); double-click focuses to 1-hop neighborhood (`App.tsx:948`, `graphNodes` `App.tsx:455-465`). |
| Multi-hop-in-one-view is MVP-out | **Violated** | Explorer defaults to **2-hop** (`useState<1\|2>(2)`, `App.tsx:233`) with a 1-hop/2-hop toggle (`App.tsx:867-871`) rendering 2 hops simultaneously — explicitly deferred by §2/§4. Either the spec needs a dated amendment or the default/toggle is scope creep. |

## §3 Retrieval funnel — always visible after search

| Requirement | Verdict | Evidence |
|---|---|---|
| Funnel readout after any search/prefetch with pipeline numbers | **Missing in Explorer** (implemented in backend) | No funnel UI in `App.tsx`. Backend `pack_retrieval_funnel` (`graph_view.py:525-552`) produces the exact spec line and is attached at `graph_runtime.py:931`, but the Explorer query tab is a client-side preview that never calls search (`App.tsx:1165-1202`). |
| Numbers from real pipeline, not new computation | **Violated in Explorer** | Query results are token-match counts over the snapshot (`App.tsx:544-586`); "LINKED" is name/alias substring matching, not ANN seeds. |
| Seed vs expanded visual distinction with hop labels | **Missing** | Graph canvas has no search-result state; traversal highlight (`App.tsx:882,941-945`) distinguishes selected/traversal only, with no seed/expanded/hop labeling. Query tab lists linked entities as text (`App.tsx:1182-1192`) without hop distance. |
| Dropped candidates not ghosted; count in funnel | **Implemented by absence** | No ghost nodes rendered; but the compensating funnel count is also absent (above), so dropped candidates are simply invisible. |

## Summary counts

- Implemented: identity on click, re-center browsing, no raw vectors,
  no ghost nodes, hover without round-trip.
- Partial: node hover (wrong number), 1-hop neighbors (claim analogue, no
  magnitude/provenance_turns), embedding provenance (model only, no dim or
  unstamped reason), turn excerpts (per claim, not per edge).
- Missing in Explorer but present in backend packers: edge hover both
  states, all four §2 empty-state reasons, retrieval funnel.
- Missing outright: seed/expanded distinction with hop labels.
- Violations of spec as written: client-side query scoring presented as
  vector/hybrid comparison; default 2-hop simultaneous rendering.

## Decisions needed before level-6 evidence (#274–#276)

1. Is OC-MVP-4 judged against the noun pane (backend packers + fountain
   pane) or the entity/claim Explorer? The mapping differs completely;
   the criteria issue #304 should record which surface is authoritative,
   or the spec needs a dated amendment re-targeting §§1–3 at
   entity/claim analogues.
2. 2-hop default: amend spec (dated) or change Explorer default to 1-hop.
3. Query playground: label as illustrative-only with no relevance claim,
   wire it to the real search/funnel payload, or remove scoring.

## Level-6 human evidence still needed

Per DEFINITION_OF_DONE, pane work is not done below level 6: a named human
observer must use the running pane against live data and attach the
artifact. Still required, none of it satisfiable by this static mapping:

- Observer runs the pane at the Sprint 1 candidate SHA on a live owner
  snapshot; records hover on node and edge (in and out of search), click
  1-hop expansion, re-center, and a real search with funnel readout —
  screenshots or screen recording per interaction, observer named.
- Each §2 empty state exercised or explicitly recorded as not reachable
  in current data: zero-edge node, unavailable provenance turn,
  graph_degraded turn, unpassported turn, unstamped embedding.
- Seed vs expanded distinction observed in a real search, or recorded as
  missing against OC-MVP-4 with the gap carried into #304's verdict.
- Observer inference recorded (#271 analogue for #260 is #276
  consolidation): what the observer concluded about provenance from the
  pane alone, without reading code or logs.
- Maintainer acceptance against criteria issue #304; row OC-MVP-4 stays
  Open in RELEASE_CRITERIA.md until then.
