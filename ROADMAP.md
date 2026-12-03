# hermes-memory roadmap

This is the public plan and the file dev agents work from. `main` stays a working plugin. Features ship as release updates. New behavior merges turned off until its own benchmark says to turn it on.

Rules: the production DB is `hermes_memory_installed` on 5452. Make no writes there without a fresh `pg_dump -Fc` into `/home/rswan/hermes-memory-backups/` and Ray's explicit yes after you've shown the counts. Never touch 5450. Evals run only on `*_eval` databases. Make no edits in `src/`, `~/.hermes`, or profile configs. Print no secrets. Don't open PRs or push to main.

Also: tests first (RED then GREEN). Migrations take the next free V number (on 2026-12-03 the highest file in `sql/migrations/` is `V24`; V4 and V5 were never used; re-check `ls sql/migrations` at merge). Every reported number cites its source file, otherwise write `not run` or `unknown`. Red CI blocks merge.

Ray opens and merges PRs. Agents push the working branch and stop.

The version in `pyproject.toml` on `main` at the v1.0.1 tag is `1.0.1`. Sprint tags below start from that. They are the intended next tags, not tags that exist.

## How to use this file

- Update an item's **Status** in the same PR as the work. Do not leave a finished item at `Not started`.
- Only Ray reorders items, moves them between sprints, or changes exit criteria. An agent may propose a change in the PR body and does not apply it.
- **Done** requires the exit-criteria number and the file that number comes from. "Tests passed" is not Done. A missing number is `not run`.
- A sprint is done when its release exit test has a source file and the tag matches `pyproject.toml` and `CHANGELOG.md` (the check already in `.github/workflows/ci.yml`).
- LOE is a T-shirt size plus a rough agent-day range. Every LOE below is an **estimate**, not a measurement.
- Do not start an optional item while a core item it depends on is open.

Recommended, not created: one GitHub milestone per sprint below, and the labels `good-first-issue` and `help-wanted` on backlog cuts. This file does not create issues, milestones, or labels.

## Release train

- `main` is always releasable. A red required check blocks merge.
- **The date is fixed and the scope moves.** Each sprint tags on its target date. An item that is not green rides the next release behind its flag (default off). The tag is not slipped to finish it. Must-be-green lists are in the date table.
- New modules merge behind a flag that defaults off. Item 1 (the manifest) is what makes that the normal path instead of a one-off config key.
- A module's default flips to on only after its benchmark delta is in a file and no named category regresses. The flip is its own commit, cited in the release notes.
- Rollback is the flag back to off, plus the previous tag. The manifest records the flag. Uninstall/reinstall of a tag is the operator path `scripts/release_gate.py` already describes. A database migration that is not a flag stays additive so the previous tag still boots.

## Where the track starts

Work starts after the LongMemEval-S 500 run on v1.0.1 finishes. That run is in progress. This roadmap did not read its output. Finished accuracy is `not run`.

Figures marked **MEM-8** are from Ray's read-only pass on 2026-12-02 over the shared 181 answered questions of that in-progress run (0 temporal, 0 knowledge-update, and 0 assistant questions in those 181). They are not a file in this repository and they are not a finished 500 score.

MEM-8, as Ray stated it: 49 multi-session misses in the tiered-off/on union; retrieval incomplete for 67–80% of misses; about 92% of the multi-session misses are counting, sum, or duration; 0 of 230 multi-session evidence turns have claims.

## Dates

These dates are a calendar laid on the LOE estimates. They are not a measurement of velocity. Ray can change any assumption below and the dates move with it.

- Sprint 1 starts Monday 7 December 2026. That is the first working day after the LongMemEval ingest ETA of about Friday 4 December 2026. The 500-question run itself is still `not run` to completion.
- One agent-day is one working day. Sprints run one at a time, one agent, no overlap.
- Each sprint's build length is the **top** of the LOE range for every item in that sprint, added together. Sprint 1 also adds the top of each CI gap that is not already inside those items: required checks 1, clean-venv wheel 1, fresh-migrate image 2, upgrade/rollback job 3, wheel upload 1. The fixture smoke is inside item 2's 5 days. The live model smoke is not in these totals.
- Review: **1 working day per pull request**, after the build for that PR, before the next PR starts. Ray merges every PR. Sprint 1 assumes 4 PRs (manifest, harness, isolation + CONTRIBUTING, CI bundle). Sprints 2–8 assume 1 PR each. Sprint 9 assumes 6 (five models and the curator). Sprint 10 assumes 2 (v1.9.0 and v1.9.1).
- Plus **1 release-buffer day** at the end of each sprint.
- Skip Saturday, Sunday, 24 December 2026, 25 December 2026, 31 December 2026, and 1 January 2027. No other holidays are skipped.
- Of item 12's 12-day top, **8 days are assumed for v1.9.0** (throughput, poisoning, retention, re-embed) and **4 days for the 10M test**. That split is not in the original LOE. It is only so the two tags have dates.

**The date is fixed and the scope moves.** A sprint tags on its target date. Any item that is not green rides the next release, behind its flag, default off. The tag is not held for it.

Sprint 7, 8, 9, and 10 are optional. If one is skipped, later sprints start the next working day after the previous sprint's target, and their target dates move earlier by that sprint's working-day length (build + review + buffer).

| Sprint | Version | Start | Target | Working days | Must be green to tag |
|---|---|---|---|---|---|
| 1 | v1.1.0 minor | Mon 7 Dec 2026 | Tue 19 Jan 2027 | 28 | CI lint, property, and integration green. Tag matches `pyproject.toml` and `CHANGELOG.md`. Owner-isolation test green. Defaults for `retrieval_mode`, `extract_mode`, and `tiered_injection` match v1.0.1. |
| 2 | v1.1.1 patch | Wed 20 Jan 2027 | Wed 27 Jan 2027 | 6 | Those three CI jobs still green. Defaults from v1.1.0 unchanged. Baseline sweep arm JSON committed under `docs/evals/`. |
| 3 | v1.2.0 minor | Thu 28 Jan 2027 | Mon 8 Feb 2027 | 8 | CI green. Quantity flag **off** unless a cited JSON shows no category regression. Two-$15 no-collapse test green. |
| 4 | v1.3.0 minor | Tue 9 Feb 2027 | Tue 16 Feb 2027 | 6 | CI green. `lexical_arm` default false. Owner-scoped lexical test green if the flag ships; if the arm is not ready it rides to the next tag. |
| 5 | v1.4.0 minor | Wed 17 Feb 2027 | Mon 22 Feb 2027 | 4 | CI green. Lookup accuracy does not drop vs the unrouted baseline JSON. Router flag off if that file is missing. |
| 6 | v1.5.0 minor | Tue 23 Feb 2027 | Mon 1 Mar 2027 | 5 | CI green. `vector_k` still 12 and the injection cap still 1080. Adaptive arm either has a JSON or rides forward. |
| 7 optional | v1.6.0 minor | Tue 2 Mar 2027 | Wed 10 Mar 2027 | 7 | Skip the tag if the item is still Maybe. If tagged: CI green, and the pass is not on the default prefetch. |
| 8 optional | v1.7.0 minor | Thu 11 Mar 2027 | Wed 24 Mar 2027 | 10 | CI green. `doc_tools` default off. Fixture test green, or the module rides forward. |
| 9 optional | v1.8.0 then v1.8.x | Thu 25 Mar 2027 | Fri 23 Apr 2027 | 22 | Each patch tags only with its own `docs/evals/` JSON. No JSON, no claim for that model. Curator is the last patch in the window. |
| 10 optional | v1.9.0 | Mon 26 Apr 2027 | Thu 6 May 2027 | 9 of 15 | CI green. Owner-isolation test still green. Poisoning test green, or that guard rides to v1.9.1. 10M is not required. |
| 10 optional | v1.9.1 | Fri 7 May 2027 | Fri 14 May 2027 | 6 of 15 | The 10M report exists, or this tag is not cut. |

If optional sprints are skipped, later targets move earlier by the working days in the table above (7, 10, 22, and 15).

| If you skip | Next sprint starts | That sprint's new target | Core track (through v1.5.0) |
|---|---|---|---|
| Nothing | as in the table | as in the table | Mon 1 Mar 2027 |
| Sprint 7 only | Sprint 8 on Tue 2 Mar 2027 | v1.7.0 on Mon 15 Mar 2027 | unchanged, Mon 1 Mar 2027 |
| Sprints 7 and 8 | Sprint 9 on Tue 2 Mar 2027 | v1.8.0 window ends Wed 31 Mar 2027 | unchanged |
| Sprints 7–9 | Sprint 10 on Tue 2 Mar 2027 | v1.9.1 on Mon 22 Mar 2027 | unchanged |
| Sprints 7–10 | — | Core track ends at v1.5.0 on Mon 1 Mar 2027 | Mon 1 Mar 2027 |

Skipping a sprint does not move sprints that already finished. Dates above assume the skip is decided before that sprint's start.

## Sprint table

| Sprint | Release | Items | What users get | Release exit |
|---|---|---|---|---|
| 1 | **v1.1.0** minor, target Tue 19 Jan 2027 | 1 manifest, 2 harness, 4 owner-isolation + CONTRIBUTING, CI/CD gaps that do not call a paid model | Same default memory behavior. A manifest and doctor if they are green. A CONTRIBUTING section for modules. CI that installs a wheel and migrates a fresh database if those jobs are green. | Must-be-green list above. Anything else in the sprint rides to v1.1.1 behind its flag. |
| 2 | **v1.1.1** patch, target Wed 27 Jan 2027 | 3 fixed retrieval sweeps (k, cap, tiered, hybrid) | No default change. A published sweep JSON for every arm that finished. | Must-be-green list above. Unfinished arms ride to the next patch. |
| 3 | **v1.2.0** minor, target Mon 8 Feb 2027 | 5 typed quantities + SQL aggregate | Opt-in counting and sums if the flag is in the tag. Default stays off unless the exit JSON is already cited. | Must-be-green list above. |
| 4 | **v1.3.0** minor, target Tue 16 Feb 2027 | 6 lexical arm + recency RRF | Opt-in lexical retrieval if it is green. Default off. | Must-be-green list above. |
| 5 | **v1.4.0** minor, target Mon 22 Feb 2027 | 7 question-type routing | Lookup stays on today's path when the router ships. | Must-be-green list above. |
| 6 | **v1.5.0** minor, target Mon 1 Mar 2027 | 8 adaptive k | An opt-in stop rule if the JSON exists. k=12 and the 1080-token cap stay the default. | Must-be-green list above. |
| 7 optional | **v1.6.0** minor, target Wed 10 Mar 2027, skippable | 9 cached query-time extraction, counting only | Nothing, unless the sweep residue says to build it. | Skip the tag if the item is still Maybe. |
| 8 optional | **v1.7.0** minor, target Wed 24 Mar 2027, skippable | 10 docs-as-memory | Opt-in doc tools. Default off. | Must-be-green list above. |
| 9 optional | **v1.8.0** then patches, window ends Fri 23 Apr 2027, skippable | 11 small models, one per patch; curator last | One opt-in local model at a time, each only with its JSON. | Must-be-green list above. |
| 10 optional | **v1.9.0** Thu 6 May 2027, **v1.9.1** Fri 14 May 2027, skippable | 12 throughput, poisoning, re-embed, retention; 10M-turn test last | Safer deletes and a documented ingest profile. Not a 10M claim until v1.9.1. | v1.9.0 must-be-green list. v1.9.1 only if the 10M report exists. |

## Summary

| # | Item | Sprint | Core / optional | LOE (estimate) | ROI | Verdict |
|---|---|---|---|---|---|---|
| 1 | Module manifest | 1 | Core | L, 4–8 agent-days | Later modules stay flag-off. No benchmark delta by itself. | Yes |
| 2 | Eval harness + landing gate | 1 | Core | M, 3–5 agent-days | Makes every later exit number real. Includes the `_eval\b` fix. | Yes |
| 3 | Fixed sweeps (k, cap, tiered, hybrid) | 2 | Core | M, 2–4 agent-days plus answer-model spend (`unknown` $) | Tests k=12 and the ~1080-token cap before new retrieval code. | Yes |
| 4 | Owner-isolation test + CONTRIBUTING | 1 | Core | S, 1–2 agent-days | Required before asking other people to run and extend the plugin. | Yes |
| 5 | Typed quantities + SQL aggregate | 3 | Core | M, 3–6 agent-days | MEM-8 counting/sum/duration misses. 0/230 evidence turns have claims. | Yes |
| 6 | Lexical arm + recency RRF | 4 | Core | M, 2–4 agent-days | The 67–80% retrieval-incomplete misses, for exact tokens. Flag stays off. | Yes |
| 7 | Question-type routing | 5 | Core | S, 1–2 agent-days | Lookup questions skip the wide path. | Yes |
| 8 | Adaptive k | 6 | Core as a measurement | S–M, 1–3 agent-days plus answer-model spend (`unknown` $) | A stop rule instead of another fixed k. Defaults do not flip here. | Yes |
| 9 | Cached query-time extraction (counting only) | 7 | Optional | M, 3–5 agent-days | Only the counting residue left after 3, 5, and 8. | Maybe |
| 10 | Docs-as-memory | 8 | Optional | L, 5–8 agent-days | Docs questions, not the 49 multi-session misses. | Maybe |
| 11 | Small models + background curator | 9 | Optional | XL, 8–15 agent-days if all of it ships | Residue after the rules. Curator is the expensive part. | Maybe |
| 12 | Throughput, poisoning, retention; 10M last | 10 | Optional | L–XL, 6–12 agent-days; 10M is the top of that range | Scale and abuse resistance. 10M does not gate v1.9.0. | Maybe |

## Items

### 1. Modular scaffolding and load manifest

**Core. Sprint 1.** Status: Not started.

**Goal.** Fixed slots: on write, at retrieval, on rank, in the background. Each module has a flag that defaults off, and brings its own tables, migration, tests, and benchmark delta. The installer reads and writes one manifest: modules on, versions, migrations applied, dependency checks, a doctor/drift command, and secrets named only by env var. The manifest records embedder model and version. The module interface takes batched writes. Derived tables carry source turn ids so deletes propagate.

**Spec.** None yet. This section is the brief.

**Depends on.** The finished LongMemEval 500 is the start gate for the track, not a code dependency.

**Exit.** On a throwaway `*_eval` database: install from the manifest, enable one fixture module, migrate, turn the flag off, and show the doctor reports drift when that module's table is dropped by hand. Conversation row count is unchanged across rollback (cited from the test output). No production DSN.

**LOE.** L, 4–8 agent-days (estimate).

**ROI.** Items 5–11 can land dark. No MEM-8 category moves until a later module is enabled.

**Verdict.** Yes.

### 2. Experiment harness and landing gate

**Core. Sprint 1.** Status: Not started.

**Goal.** Answer-only re-runs on a database the real migrations already built. Before any answer-model call, refuse unless landed/landable embeddings are at least 98% (Ray's bar; see Open decisions). Record per answer: tokens, latency, and cost when the API returns it; otherwise dollars are `unknown`. The CI smoke that runs on every PR is a fixture with no hosted model (see Release engineering). A live ~30-question smoke is weekly or manual, not every push.

**Spec.** [Retrieval widening and answer-only ablation](docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md).

**Depends on.** Item 1 if the harness toggles modules. It may set existing config fields before the manifest exists.

**Exit.**

- The harness accepts `hermes_memory_eval_longmemeval_500` and refuses `hermes_memory`, port 5450, and port 5452. Today `scripts/eval_memory.py` uses `_eval\b`, which rejects that name because `_` is a word character (checked 2026-12-03; the spec has the table).
- A fixture with 97 embeddings out of 100 exits before the answer stub. 98 of 100 calls the stub.
- No `--reuse-dsn`. No raw turn text in the JSON.

**LOE.** M, 3–5 agent-days (estimate).

**ROI.** MEM-8's 67–80% incomplete-retrieval claim cannot be re-measured without this. The four empty injections in that pass are why the landing gate exists. That count is MEM-8, not re-counted here.

**Verdict.** Yes.

### 3. Fixed retrieval sweeps

**Core. Sprint 2.** Status: Not started. This used to sit inside adaptive k. It runs as soon as the harness exists, before quantity rows, lexical search, or routing.

**Goal.** One factor at a time from the v1.0.1 baseline: `vector_k` 12 (code default, `config.py`), injection cap `int(min(max_tokens, 1200) * 0.9)` = 1080 when `max_tokens` is 1200 (`src/hermes_memory/tokens.py`), `tiered_injection` on and off, `retrieval_mode` vector and hybrid. Record `min_similarity` explicitly (0.58 is the code default; 0.55 was the in-progress run's user config). Do not change those defaults in this sprint.

**Spec.** [Retrieval widening](docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md) §3.3, the fixed arms only.

**Depends on.** Item 2. Not on items 5–8.

**Exit.** One JSON under `docs/evals/` with gold-session coverage, accuracy by question type, tokens, prefetch p95, and cost or `unknown`, per arm. The v1.1.1 tag does not change `vector_k` or the cap.

**LOE.** M, 2–4 agent-days (estimate), plus answer-model and judge tokens. Dollars `unknown`.

**ROI.** This is the measurement of MEM-8's k=12 and ~1080-token cap, before we build more retrieval. It decides how much of items 6 and 8 are still needed.

**Verdict.** Yes. Running it is the verdict. Flipping a default is not.

### 4. Owner-isolation test and CONTRIBUTING

**Core. Sprint 1.** Status: Not started. Split out of the old scale bundle so it lands before the project asks other people to run it. The 10M-turn test stays in item 12.

**Goal.** A test that owner B's delete does not remove owner A's rows. `CONTRIBUTING.md` states the module flag, the `*_eval` rule, tests first, the next V number, and that Ray merges.

**Spec.** None beyond this section and the rules at the top of this file.

**Depends on.** None for the test. The CONTRIBUTING paragraph names item 1's flag even if the manifest PR is still open; update the paragraph in the manifest PR if the flag name changes.

**Exit.** The test file path and a green CI run of that test. The CONTRIBUTING diff is in the same release tag.

**LOE.** S, 1–2 agent-days (estimate).

**ROI.** Public-repo trust. Not a MEM-8 accuracy move.

**Verdict.** Yes.

### 5. Typed quantity rows and SQL aggregate

**Core. Sprint 3.** Status: Not started.

**Goal.** Rules write counts, amounts, units, currency, and event dates. Prefetch answers count, sum, date-diff, and latest from SQL. No general model per turn. Flag default off until the exit file shows no category regression.

**Spec.** [Typed fact extraction and answer-time aggregation](docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md).

**Depends on.** Items 1 and 2. Migration number is the next free V at merge, V25 only if that is still true.

**Exit.** On the reused LongMemEval `*_eval` database, after a rules backfill of that eval database only: counting, sum, and duration accuracy beside retrieval completeness, JSON path cited. No other category drops against the finished v1.0.1 500 JSON (`not run` until that file exists). Two distinct $15 events do not collapse under `claims_current_key`.

**LOE.** M, 3–6 agent-days (estimate).

**ROI.** MEM-8: about 92% of multi-session misses are counting, sum, or duration, and 0 of 230 evidence turns have claims. SQL does not fix a turn the retriever never returned (items 3, 6, and 8).

**Verdict.** Yes.

### 6. Lexical arm and recency as its own RRF list

**Core. Sprint 4.** Status: Not started.

**Goal.** Postgres `tsvector` on the served vector path, `lexical_arm` default off, plus recency as its own RRF list. Not a revived weighted sum (`docs/CORRECTIONS.md` #8). `ts_rank_cd` is not Okapi BM25. Current-and-previous rendering for knowledge-update stays behind the same flag rule.

**Spec.** [Temporal signal, lexical retrieval, and supersession](docs/superpowers/specs/2026-12-03-temporal-lexical-retrieval-design.md).

**Depends on.** Items 1 and 2.

**Exit.** Flag on: a turn under `min_similarity` with an exact rare token is returned for that owner only. The block stays inside the cap. Coverage JSON against flag off. Lexical p95 is reported; the spec's 30 ms figure is a target (`not run`). The v1.3.0 default flag is false.

**LOE.** M, 2–4 agent-days (estimate).

**ROI.** MEM-8 retrieval incompleteness is 67–80% of misses. Names and amounts are exact tokens.

**Verdict.** Yes.

### 7. Question-type routing

**Core. Sprint 5.** Status: Not started.

**Goal.** Keyword routes: `count`, `sum`, `date_diff`, `latest`, `lookup`. Lookup keeps today's path. A learned router is item 11 and has to beat these keywords.

**Spec.** Routing section of the [typed-fact spec](docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md) and the [competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §4.3.

**Depends on.** Item 5 for the aggregate routes. Item 2 to score misroutes.

**Exit.** Agreement with a hand-labeled route file cut from the finished 500. No lookup accuracy drop versus unrouted. Counting questions are the ones that receive the aggregate line when the flag is on. Temporal and knowledge-update routes are `not run` on the MEM-8 181, which has none of those questions.

**LOE.** S, 1–2 agent-days (estimate).

**ROI.** Stops lookup questions paying a wide path. No MEM-8 misroute count exists.

**Verdict.** Yes.

### 8. Adaptive k

**Core as a measurement. Sprint 6.** Status: Not started.

**Goal.** After the fixed sweeps, add a stop rule: raise k until the similarity gap falls or the last batch adds no new session. Tiered pointers hold the tail. Do not change the default k or cap in this sprint.

**Spec.** Adaptive-depth section of the [competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §4.4. Same-session quantity packing, if used, waits on item 5.

**Depends on.** Items 2 and 3. The fixed arms are already recorded.

**Exit.** Adaptive-arm JSON with coverage, accuracy, tokens, and p95. An arm over the graph-layer 300 ms budget at 10k turns is reported and is not the default. The 10k cell is `not run` until that corpus exists.

**LOE.** S–M, 1–3 agent-days (estimate), plus answer-model spend (`unknown` $).

**ROI.** A stopping rule instead of guessing another fixed k. Item 3 already answered "is 12 too small."

**Verdict.** Yes for the measurement. Not for a silent default change.

### 9. One cached query-time extraction pass, counting questions only

**Optional. Sprint 7.** Status: Not started.

**Goal.** If a counting question still has no quantity rows after rules and retrieval, one extraction pass over the candidate turns, SQL for the count, cache with the span ids scanned. Second pass: no model. Not lookup, sum, or temporal. Not the default prefetch. Whether this may exceed 300 ms is an open decision.

**Spec.** Retrieval spec §3.4, narrowed to counting. [Phase 2 notes](docs/superpowers/specs/2026-12-03-phase2-small-models-design.md) if the pass is a small model.

**Depends on.** Items 2, 3, 5, 7, and 8. Start only if the sweep JSON shows a counting residue the rules did not fill.

**Exit.** First pass: model calls ≤ counting questions. Second pass over the same span ids: 0. A cached count does not cover spans that were not scanned.

**LOE.** M, 3–5 agent-days (estimate). Model dollars `unknown`.

**ROI.** MEM-8: only 3 (tiered off) and 1 (tiered on) misses had every evidence turn and still failed. The residue may be small. That is why the sprint tag is skippable.

**Verdict.** Maybe.

### 10. Docs-as-memory

**Optional. Sprint 8.** Status: Not started.

**Goal.** Deterministic Doc/Section/Symbol/ConfigKey graph linked to today's File/Imports ingest. No LLM, no supersession, commit-stamped. `doc_tools` default off. This repo first.

**Spec.** [Docs as memory](docs/superpowers/specs/2026-12-03-docs-as-memory-design.md).

**Depends on.** Item 1. Not on items 5–9.

**Exit.** Fixture `doc_config` returns path and commit, not another owner's conversation. No secret-like config value in graph properties. No LLM call in the test.

**LOE.** L, 5–8 agent-days (estimate).

**ROI.** Not the 49 multi-session misses. Contributor-facing doc search.

**Verdict.** Maybe.

### 11. Phase 2 small models, one at a time, including the background curator

**Optional. Sprint 9.** Status: Not started. One model per patch.

**Goal.** Local ONNX on a T1000 (4 GB) plus CPU, beside nomic, only where rules lost. Order: router head only if it beats item 7; salience head only if it beats `_is_noise` without dropping short facts; GLiNER-small; MiniLM-L6 reranker; DeBERTa-v3-small NLI. `bge-reranker-v2-m3` is out (568M parameters, cited in the Phase 2 note).

The curator is last in this sprint. It runs in GPU idle time, never on the prompt path, and maintains a rebuildable derived table: orphan and broken-row repair (#118's missing Turn vertices are the example; that fix is in review, not done), typed facts ahead of a question, supersession marks, session and topic summaries, dedupe, and decay. Each derived row has source turn ids, a rule or model version, and summary plus hash only. Letta sleep-time agents are the prior art and they use a general LLM ([competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §2.3).

**Spec.** [Phase 2 small models](docs/superpowers/specs/2026-12-03-phase2-small-models-design.md).

**Depends on.** Items 1, 2, and 5 before GLiNER or the curator writes quantity rows. Item 7 before a learned router replaces keywords.

**Exit.** Per patch, a `docs/evals/` JSON with device, p50/p95, RSS, and the delta against the rule. Blank latency stays blank. Curator: delete the derived table, rerun, row count matches; deleting a source turn deletes its derived rows; prefetch does not call the curator.

**LOE.** XL, 8–15 agent-days (estimate) for all of it. One model is S–M, 1–3 agent-days (estimate). GPU numbers are `not run` until a T1000 is on the harness.

**ROI.** Residue after items 3, 5, 6, and 8. MEM-8 does not by itself justify five models.

**Verdict.** Maybe. The curator stays Maybe even if one reranker later becomes Yes.

### 12. Throughput, poisoning, retention, and the 10M-turn test

**Optional. Sprint 10.** Status: Not started. The 10M-turn test is the last checkbox. v1.9.0 can ship without it.

**Goal.**

- Write throughput. Ray describes ingest as DB-write bound at about 600 s per question. **No source file in this repo.** Confirm or replace it with a named profile log. Work is batched writes and `COPY`, plus async graph and embed writes, on item 1's batch interface.
- Memory-poisoning guard. Extend `tests/test_prompt_injection_safety.py`. No spec yet; name the check in the PR.
- Deletion and retention, with the owner-isolation test from item 4 still green.
- Live re-embedding when `embed_model` changes. Item 1's manifest already records the version.
- HNSW tuning and owner partitioning. The 10M-turn p95 is the last exit, `not run` until the corpus and the machine are named. Graph-layer 10k-turn budget: [2026-11-14 graph layer](docs/superpowers/specs/2026-11-14-graph-layer-design.md) §6 and §9. That 10k number is a target, not a result in this file.

**Depends on.** Item 1 for batched writes. Item 4's isolation test must stay green.

**Exit.** v1.9.0: the profiled seconds-per-question log, the poisoning test, and retention docs. v1.9.1: the 10M report, or no tag.

**LOE.** L–XL, 6–12 agent-days (estimate). The 10M run is the part that dominates.

**ROI.** Scale and abuse resistance, not the MEM-8 49 misses.

**Verdict.** Maybe. Do not block earlier releases on a corpus that does not exist.

## Release engineering / CI-CD

Audit date 2026-12-03, from the files named. Branch protection on GitHub was not read. Whether a check is "required" is `unknown` from the repo.

### What exists

| Piece | Where | What it does |
|---|---|---|
| CI on pull requests, on push to `main`, on tags `v*`, and a daily cron `17 3 * * *` | `.github/workflows/ci.yml` | Not on push to other branches. A PR from a feature branch still runs CI. |
| Lint | `ci.yml` job `lint` | `ruff check src tests`, a write-path log grep, `mypy`. Install is `pip install -e ".[dev]"`. |
| Property tests | `ci.yml` job `property` | `pytest tests/property` on Python 3.11 and 3.12. |
| Integration from a fresh database | `ci.yml` job `integration` | Builds `docker/Dockerfile` as `hermes-memory-postgres:ci` (the project's AGE + pgvector image), starts it empty as `hermes_test`, runs `scripts/migrate.py`, then `pytest --migrate` for integration, store, and idempotent tests. A grep refuses `hermes_memory` in two test files. |
| Nightly embed smoke | `ci.yml` job `nightly-ollama-e2e` | `if: github.event_name == 'schedule'` only. Installs Ollama, `ollama pull nomic-embed-text`, runs `hermes-memory-verify --require-embed`. No paid model API. It does spend runner minutes and a model download. |
| Tag release | `ci.yml` job `release` | On `refs/tags/v*`, after lint, property, and integration. Checks the tag equals `v` + `pyproject.toml` version and that `CHANGELOG.md` has `## [$VERSION]`. Publishes a GitHub Release with `generate_release_notes`. No wheel or other build artifact is uploaded. |
| Daily health smoke | `.github/workflows/librarian-health.yml` | Cron `0 9 * * *` and `workflow_dispatch`. Uses `pgvector/pgvector:pg17` (not the AGE image), database name `hermes_memory`, port 5450, on an ephemeral runner. The file's own comment says this is not the operator's database. On failure it opens a GitHub issue with `secrets.GITHUB_TOKEN`. |
| Operator release gate | `scripts/release_gate.py` | Default is offline static checks. `--live --execute` installs, verifies, uninstalls, and reinstalls in a temporary venv and temporary `HOME` against a release-gate database. It refuses ports 5450 and 5452. Not called from `ci.yml`. |
| Eval DSN guard | `scripts/eval_memory.py`, `scripts/eval_golden_conversation.py` | Refuse a DSN unless the name matches `_eval\b` or `hermes_release_gate_`. The `_eval\b` form rejects `hermes_memory_eval_longmemeval_500`. Item 2 fixes the new harness. These scripts are not a CI job. |
| Release criteria | `RELEASE_CRITERIA.md` | A destination table, not a workflow. Its status snapshot is `origin/main` at `58e2662` (2026-09-08). It says a human-judged golden set in CI is Production (`RQ-PROD-1`) and does not block an MVP cut. Re-read before treating a row as closed. |
| "Required checks" | `scripts/pr-wait-and-fix.sh` | The comment says wait for property and integration, and continue if the watch times out or the checks are not required. That is not proof of branch protection. |

Other workflows (`opencode-*.yml`, `pr-review-autofix.yml`) are review bots. They read `secrets.MODEL_API_KEY` and `secrets.GITHUB_TOKEN`. They are not the test gate. No workflow file contains a key value. The benchmark smoke, when it needs a model, should use the existing secret **name** `MODEL_API_KEY` and must not print it.

### Gaps

| Gap | LOE (estimate) | ROI | Verdict | Money |
|---|---|---|---|---|
| Required checks on `main` (lint, property, integration) set in GitHub branch protection. Not visible in the repo. | S, under 1 agent-day, plus Ray clicking the setting | Red CI actually blocks merge, which the rules already require. | Yes | Runner minutes only, same jobs as today. |
| CI on push to feature branches, not only PRs and `main`. `ci.yml` `push.branches` is `[main]` plus tags. | S, under 1 agent-day | Agents see red before opening a PR. Duplicates PR CI if both run. | Maybe | Doubles runner minutes on branches that also open PRs. Prefer PR CI plus the daily cron unless a branch sits unpushed as a PR. |
| Clean-venv wheel install (`python -m build`, then `pip install` the wheel in a fresh venv). Today CI uses `pip install -e ".[dev]"`. | S, 1 agent-day | Catches a broken package that editable install hides. `release_gate.py` already does a venv install, locally. | Yes | Runner minutes. No API. |
| Migrations from zero on a fresh Postgres + AGE + pgvector service. The integration job already migrates an empty database, but the image is `docker/Dockerfile`, not a stock service container. `librarian-health.yml` uses stock `pgvector/pgvector:pg17`, which does not ship AGE. | S–M, 1–2 agent-days | One image story. Stop the health job from looking like an AGE migrate. | Yes | Runner minutes. No API. |
| Upgrade from the previous `v*` tag, then rollback to that tag, in CI. `release_gate.py` can cycle install/uninstall when an operator passes `--execute`. It is not wired to Actions, and it does not install the previous tag. | M, 2–3 agent-days | The release-train rollback path is a job, not a paragraph. | Yes | Runner minutes. No API if the check is install plus migrate, not a benchmark. |
| ~30-question benchmark smoke. Not in CI. | M, 2–3 agent-days, mostly item 2 | A standing signal that retrieval did not fall over. | Yes, split in two | **The fixture smoke (stub model, no `MODEL_API_KEY`) is runner minutes and belongs on every PR. A live answer-model smoke reads `secrets.MODEL_API_KEY` and costs money per run. Do not put the live one on every push or PR.** Weekly schedule or `workflow_dispatch` only. |
| Tag-triggered release already exists (`ci.yml` job `release`) and checks version plus changelog. It does not upload a wheel. | S, under 1 agent-day to attach the wheel built by the clean-venv job | Users can install the tag without cloning. | Yes | Runner minutes. |
| Nightly or weekly longer benchmark (the widening arms, not 30 questions). The existing nightly job is Ollama embed verify, not LongMemEval. | M, 2–4 agent-days | Trend on the MEM-8 categories without blocking a PR. | Maybe | **Live arms cost answer-model and judge tokens every night. Weekly `workflow_dispatch` default, not a nightly, until a dollar figure exists (`unknown` now).** The Ollama nightly already spends a model download and runner time; leave it. |

Sprint 1 is where the free gaps land (required checks, wheel, fresh migrate, upgrade/rollback job, wheel on the GitHub Release, fixture smoke). The paid smokes stay off the PR path. Item 3's full sweeps are Sprint 2, not the every-PR smoke.

## In review, not done

**#118 agtype parameter binding.** Branch `cursor/fix-118-agtype-param-binding-b914` is on origin at `a34ae72` (ls-remote, 2026-12-03). Ray has not merged it. MEM-8 said 1,587 of 5,047 turns containing `$` lacked a Turn vertex. That count was not re-queried. The landing gate counts embeddings, not Turn vertices, until this merges and the eval database is re-ingested. Item 11's curator may repair leftovers. It does not replace the fix.

## Backlog

Unordered. Optional. LOE is an estimate. An agent does not start one unless Ray pulls it into a sprint.

| Item | LOE (estimate) | ROI | Verdict |
|---|---|---|---|
| Branded CLI installer in an isolated venv | M, 2–4 agent-days | The front door. It reads and writes the item 1 manifest, so it waits on that item. | Maybe |
| Repo cleanup and folder reorg | S–M, 1–3 agent-days | `format_injection` is defined in `provider_helpers.py`; the served prefetch only mentions it as a revert. Confirm no other caller before deleting. | Maybe |
| Docs consolidation | S–M, 1–3 agent-days | `docs/README.md` already says archived plans are not status. | Maybe |
| Spec 7 PR, rebase `wip/spec7` | S, 1–2 agent-days | Work-item splitting ([dev spec](docs/hermes-memory-dev-spec.md) Spec 7). Not a MEM-8 lever. `wip/spec7` was not on origin at ls-remote on 2026-12-03. | Maybe |
| G5 hand check of about 30 items | S, about 1 agent-day plus Ray's review | Work-memory gate. "About 30" is Ray's count, not re-counted. | Maybe |
| BEAM, 1M–10M, after LongMemEval | L, 5–10 agent-days | Scale. No BEAM number from this session. After item 2, and not before the 500 finishes. Sits next to item 12, not instead of the 10M exit. | Maybe |
| #127 review nits | S, 0.5–1 agent-day | Unknown until the review is re-read. Do not invent the nits. | Maybe |
| Dual graph-path write tax and drift; query-time entity linking misses | M, 2–4 agent-days | The served path still sets graph paths to `[]` (`provider.py`). Measure the write tax before deleting a writer. | Maybe |
| Backup hygiene | M, 2–4 agent-days | See the notes under this table. | Maybe |
| `legacy/scripts/graph_extractor.py` dollar-quoting | S, 0.5–1 agent-day | Legacy script builds `$$` Cypher and escapes quotes itself. Not the live provider path. Same class of bug as #118. | Maybe |
| Stop inlining strings in `age_props` | S–M, 1–2 agent-days | `age_cypher.py` interpolates via `age_str`, which does escape `'` and `$`. The work is parameters, not "there is no escaping." | Maybe |
| MERGE of an undeclared label creates the vlabel | S, 0.5–1 agent-day | `docs/age-quirks.md` says pre-declare. Ray reports MERGE creates the label. Reproduce on `*_eval` before editing the doc. | Maybe |
| Contributor on-ramp | M, 2–3 agent-days | Compute-aware vision, one-command benchmark, issues cut from this file. After Sprint 1's harness and CONTRIBUTING exist. Use `good-first-issue` and `help-wanted` once Ray creates the labels. | Yes, after Sprint 1 |
| A second public roadmap | — | This file is the public roadmap. Do not write another. | No |

**Backup-hygiene notes.**

- `pg_dump` restoring AGE with a stale namespace OID: Ray's report. Not re-tested. No source file.
- HTTP embed prefixes: `Embedder.embed_texts` applies `_nomic_prefix` before the local/HTTP split (`src/hermes_memory/embed.py`). On this branch the HTTP request receives the prefixed string. Re-read before patching.
- `HYBRID_AGE_EMBED_URL`: `load_dotenv_files` does `setdefault` for every `HYBRID_AGE_*` key (`config.py`). Reproduce the miss before changing the loader.

## Open decisions

Ray decides these. Agents do not.

1. Landing gate: embedded turns (`embedding IS NOT NULL`), or Turn vertices? The retrieval spec uses embeddings because #118 is unmerged.
2. Baseline `min_similarity`: 0.58 (code default) or 0.55 (the in-progress run's user config)? The harness records whichever Ray picks.
3. May a query-time model on a counting question exceed the 300 ms prefetch budget? Item 9 assumes yes, as a separate arm, not the default path.
4. Does a bare `$` mean USD, and is "three times" one row with `count_value = 3`? The typed-fact spec drafts yes. That draft is not a decision.

## Honesty log

- Finished LongMemEval-S accuracy on all 500: `not run`.
- Ingest seconds per question: `unknown` in-repo. Ray's ~600 s note is unsourced until a log is committed.
- T1000 latencies: `not run`.
- Dollar cost of a sweep arm or a live 30-question smoke: `unknown`.
- Whether GitHub required checks are enabled: `unknown` (not in the repo).
- LOE ranges: estimates, 2026-12-03. Not velocity data.
