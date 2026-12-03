# hermes-memory roadmap

Dev agents work from this file. It is the ordered track for the project. After Ray edits it, it is also the public open-source roadmap.

Rules: the production DB is `hermes_memory_installed` on 5452. Make no writes there without a fresh `pg_dump -Fc` into `/home/rswan/hermes-memory-backups/` and Ray's explicit yes after you've shown the counts. Never touch 5450. Evals run only on `*_eval` databases. Make no edits in `src/`, `~/.hermes`, or profile configs. Print no secrets. Don't open PRs or push to main.

Also: tests first (RED then GREEN). Migrations take the next free V number (on 2026-12-03 the highest file in `sql/migrations/` is `V24`; V4 and V5 were never used; re-check `ls sql/migrations` at merge). Every reported number cites its source file, otherwise write `not run` or `unknown`. Red CI blocks merge.

Ray opens and merges PRs. Agents push the working branch and stop.

## How to use this file

- Update an item's **Status** in the same PR as the work. Do not leave a finished item at `Not started`.
- Only Ray reorders items or changes exit criteria. An agent may propose a change in the PR body. The agent does not apply the reorder itself.
- **Done** requires the exit-criteria number and the file that number comes from. "Tests passed" is not Done. A missing number is `not run`.
- LOE is a T-shirt size plus a rough agent-day range. Every LOE below is an **estimate**, not a measurement.
- Core items are the track that has to land for the LongMemEval misses to be measurable and, where the specs say so, fixed. Optional items are parked inside the order so Ray can drop them on LOE and ROI. Do not start an optional item while a core item it depends on is open.

## Where the track starts

Work starts after the LongMemEval-S 500 run on v1.0.1 finishes. That run is in progress. This roadmap did not read its output. Finished accuracy is `not run`.

Figures below marked **MEM-8** are from Ray's read-only pass on 2026-12-02 over the shared 181 answered questions of that in-progress run (0 temporal, 0 knowledge-update, and 0 assistant questions in those 181). They are not a file in this repository and they are not a finished 500 score. Do not cite them as CI.

MEM-8, as Ray stated it for this roadmap: 49 multi-session misses in the tiered-off/on union; retrieval incomplete for 67–80% of misses; about 92% of the multi-session misses are counting, sum, or duration; 0 of 230 multi-session evidence turns have claims.

## Summary

| # | Item | Core / optional | LOE (estimate) | ROI | Verdict |
|---|---|---|---|---|---|
| 1 | Module manifest | Core | L, 4–8 agent-days | Later modules stay flag-off and deletable. No benchmark delta by itself. | Yes |
| 2 | Eval harness + landing gate | Core | M, 3–5 agent-days | Makes every later exit number real. Includes the `_eval\b` fix and a CI smoke. | Yes |
| 3 | Typed quantities + SQL aggregate | Core | M, 3–6 agent-days | The MEM-8 counting/sum/duration misses, once the turns are retrieved. 0/230 evidence turns have claims. | Yes |
| 4 | Lexical arm + recency RRF | Core | M, 2–4 agent-days | The 67–80% retrieval-incomplete misses, for exact tokens cosine drops. Flag stays off until the harness says otherwise. | Yes |
| 5 | Question-type routing | Core | S, 1–2 agent-days | Stops lookup questions paying the wide path. No MEM-8 number of its own. | Yes |
| 6 | Adaptive k / widening ablation | Core as a measurement | M, 2–4 agent-days plus answer-model spend (`unknown` $) | Tells us whether k=12 and the ~1080-token cap are the miss. Default does not flip in this item. | Yes |
| 7 | Cached query-time extraction (counting only) | Optional | M, 3–5 agent-days | Only the counting residue rules plus widening still miss. | Maybe |
| 8 | Docs-as-memory | Optional | L, 5–8 agent-days | Repository questions, not MEM-8. Contributor-facing. | Maybe |
| 9 | Small models + background curator | Optional | XL, 8–15 agent-days if all of it ships | Residue after rules. Curator is Letta sleep-time without a general LLM. | Maybe |
| 10 | Scale, safety, governance | Optional as a bundle | XL, 8–15 agent-days | 10M-turn tests and write throughput. Poisoning, deletion, and CONTRIBUTING should not wait on 10M. | Maybe |

## Ordered track

### 1. Modular scaffolding and load manifest

**Core.** Status: Not started.

**Goal.** Functional pieces are developed apart and turned on when their exit number exists. Fixed slots: on write, at retrieval, on rank, in the background. Each module has a flag that defaults off, and brings its own tables, migration, tests, and benchmark delta. The installer reads and writes one manifest. That file is the source of truth for what a local instance is made of: modules on, versions, migrations applied, dependency checks, a doctor/drift command, and secrets named only by env var (never the value).

Pulled into this item so later modules do not grow their own copies: the manifest records embedder model and version; the module interface takes batched writes; derived tables carry source turn ids so a delete removes the derived rows.

**Spec.** None yet. This section is the brief until a design doc exists. Do not invent the manifest schema in a drive-by.

**Depends on.** Nothing in this track. The LongMemEval 500 finishing is the start gate for the whole track, not a code dependency.

**Exit.** On a throwaway `*_eval` database: install with the manifest, turn one fixture module on, migrate, roll the flag back off, and show the doctor reports drift when a table from that module is dropped by hand. The rollback leaves conversations intact (row count before and after, cited from the test output). No production DSN in the test.

**LOE.** L, 4–8 agent-days (estimate). Installer, a manifest format, the module protocol, doctor, tests.

**ROI.** No MEM-8 category moves until a later module is enabled. What it buys is that items 3–9 can land dark. Contributor appeal is high: one place to see what a local instance is running.

**Verdict.** Yes. Without it, every flag is a one-off key and derived tables will not carry turn ids.

### 2. Experiment harness and landing gate

**Core.** Status: Not started.

**Goal.** Answer-only re-runs on a database the real migrations already built. Before any answer-model call, refuse unless landed/landable embeddings for the eval owner are at least 98% (Ray's bar; see Open decisions). Record per answer: tokens, latency, and cost when the API returns a cost; if it does not, store tokens and write `unknown` for dollars. A ~30-question smoke runs in CI on every PR. The smoke uses a tiny fixture, not the 500.

**Spec.** [Retrieval widening and answer-only ablation](docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md).

**Depends on.** Item 1's flag shape if the harness toggles modules. The harness can land first if it only sets existing config fields.

**Exit.**

- The harness accepts `hermes_memory_eval_longmemeval_500` and refuses `hermes_memory`, port 5450, and port 5452. Today `scripts/eval_memory.py` uses `_eval\b`, and that regex rejects `hermes_memory_eval_longmemeval_500` because `_` is a word character (checked 2026-12-03; the spec records the table). The fix is part of this item.
- A fixture with 97 embeddings out of 100 exits before the answer stub. 98 of 100 calls the stub.
- CI runs the ~30-question smoke and stores the JSON under the job log. Accuracy on that smoke is reported, not gated, until Ray sets a floor.
- No `--reuse-dsn`. No raw turn text in the JSON (the spec's writer test).

**LOE.** M, 3–5 agent-days (estimate).

**ROI.** Every later verdict depends on this. MEM-8's 67–80% incomplete-retrieval claim cannot be re-measured without it. The four empty injections in that pass are why the landing gate exists (generation before rows had embeddings). That count is MEM-8, not re-counted here.

**Verdict.** Yes.

### 3. Typed quantity rows and SQL aggregate

**Core.** Status: Not started.

**Goal.** Store counts, amounts, units, currency, and event dates as typed rows at write time with rules only. Prefetch answers count, sum, date-diff, and latest from SQL. A general model is not called per turn.

**Spec.** [Typed fact extraction and answer-time aggregation](docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md).

**Depends on.** Item 1 for the module flag and turn-id propagation. Item 2 to score the delta. Migration number: V25 only if it is still the next free integer at merge.

**Exit.** On the reused LongMemEval `*_eval` database, after a rules backfill of that eval database only: multi-session accuracy on counting, sum, and duration questions is reported beside retrieval completeness, with the JSON path. No other question category's accuracy drops relative to the v1.0.1 baseline JSON from the finished 500 (that baseline is `not run` until the 500 finishes). A unit test shows two distinct $15 events do not collapse to one row under `claims_current_key`. Owner isolation holds.

**LOE.** M, 3–6 agent-days (estimate).

**ROI.** MEM-8: about 92% of multi-session misses are counting, sum, or duration, and 0 of 230 evidence turns have claims. SQL does not fix a turn that was never retrieved (that is items 4 and 6). It is the consumer of the numbers once they are stored, and it is free of model calls.

**Verdict.** Yes.

### 4. Lexical arm and recency as its own RRF list

**Core.** Status: Not started.

**Goal.** A Postgres `tsvector` channel on the served vector path, flag `lexical_arm` default off, plus a recency ranking passed to RRF as its own list. Not a new weighted-sum scorer (`docs/CORRECTIONS.md` #8). `ts_rank_cd` is not Okapi BM25. Knowledge-update rendering of current and previous intervals is in the same spec and stays behind the same "flag off until measured" rule.

**Spec.** [Temporal signal, lexical retrieval, and supersession](docs/superpowers/specs/2026-12-03-temporal-lexical-retrieval-design.md).

**Depends on.** Items 1 and 2. The column is the module's migration.

**Exit.** With the flag on, a turn under `min_similarity` that contains an exact rare token is returned for that owner and not for another owner with the same session id. Token count of the block stays at or under the cap. Gold-session coverage on the reused eval DB is reported against the flag-off baseline. p95 of the lexical probe is reported; the spec's 30 ms figure is a target, not a result (`not run`). The default flag stays false in this item.

**LOE.** M, 2–4 agent-days (estimate).

**ROI.** MEM-8 retrieval incompleteness is 67–80% of misses. Names and money amounts are exact tokens. This is the cheap channel. It does not by itself raise k or the cap.

**Verdict.** Yes.

### 5. Question-type routing

**Core.** Status: Not started.

**Goal.** Keyword routes: `count`, `sum`, `date_diff`, `latest`, `lookup`. Lookup keeps today's narrow path. The other four use the aggregate SQL and, when item 6 has data, the wider budget. A learned router is item 9 and has to beat these keywords.

**Spec.** Routing section of the [typed-fact spec](docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md) and the [competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §4.3.

**Depends on.** Item 3 for the aggregate routes. Item 2 to score misroutes.

**Exit.** On a hand-labeled route set cut from the finished 500's question file (the label file path is the source): keyword agreement is reported. End-to-end, no lookup question's accuracy drops versus the unrouted baseline, and counting questions are the ones that receive the aggregate line. The 181-question MEM-8 slice has no temporal or knowledge-update items, so those two routes are `not run` until the 500 includes them.

**LOE.** S, 1–2 agent-days (estimate).

**ROI.** Avoids spending the wide path on questions that do not need it. No MEM-8 count of misroutes exists.

**Verdict.** Yes. Small, and it keeps item 7 from running on lookups.

### 6. Adaptive k and the widening ablation

**Core as a measurement.** Status: Not started. Changing `vector_k` or the injection cap as defaults is not part of the exit.

**Goal.** From the recorded baseline (`vector_k` 12, injection cap `int(min(max_tokens, 1200) * 0.9)` = 1080 when `max_tokens` is 1200, `tokens.py`), run the one-factor arms in the retrieval spec, including an adaptive stop (similarity gap or no new session in the last batch). Tiered pointers hold the tail. The default stays `vector_k` 12 and cap 1080 unless a later PR, with the JSON, asks Ray to change it.

**Spec.** [Retrieval widening](docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md) §3.3 and the adaptive-depth section of the [competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §4.4.

**Depends on.** Item 2. Items 3–5 change what "wide" is allowed to inject. The k and cap sweeps can be recorded as soon as item 2 exists; adaptive stopping that uses quantity rows waits on item 3. Do not reorder this item. Ray owns order.

**Exit.** A JSON under `docs/evals/` with, per arm: gold-session coverage, accuracy by question type, tokens, prefetch p95, and cost or `unknown`. An arm whose p95 exceeds the graph-layer 300 ms budget at 10k turns is reported and is not proposed as the default in that same report. The 10k-turn latency cell is `not run` until that corpus exists. No category regresses on the arm Ray is asked to keep.

**LOE.** M, 2–4 agent-days (estimate), plus answer-model and judge tokens. Dollar cost `unknown` until the API returns it.

**ROI.** Directly targets MEM-8's 67–80% incomplete retrieval at k=12 and the ~1080-token cap. This is the item that decides whether item 7 is worth running.

**Verdict.** Yes. The verdict is for running the ablation, not for flipping defaults.

### 7. One cached query-time extraction pass, counting questions only

**Optional.** Status: Not started.

**Goal.** If a counting question still has no `quantity_span` rows after rules and the widened retrieval, run one extraction pass over the candidate turns, compute the count in SQL, and cache rows with the span ids that were scanned. A second pass over the same spans calls no model. Not for lookup, sum, or temporal in this item. Not on the default prefetch. The 300 ms budget does not apply to the model call. Whether a counting question may pay that latency is an open decision.

**Spec.** Retrieval spec §3.4, narrowed here to counting only. [Phase 2 notes](docs/superpowers/specs/2026-12-03-phase2-small-models-design.md) if the pass uses a small model instead of a hosted one.

**Depends on.** Items 2, 3, 5, and 6. Do not start until item 6's JSON shows a counting residue that rules did not fill.

**Exit.** On the reused eval DB: model calls on the first counting pass are at most the number of counting questions, and a second run over the same span ids records 0 model calls. Counting accuracy is reported against the item 3 baseline. A cached count whose span set is smaller than a later retrieval is not served as complete (the coverage test).

**LOE.** M, 3–5 agent-days (estimate), plus model cost `unknown`.

**ROI.** Only the counting misses that survive items 3 and 6. MEM-8 said only 3 (tiered off) and 1 (tiered on) misses had every evidence turn and still failed, so the residue after widening may be small. That is why this is optional.

**Verdict.** Maybe. Build it if the item 6 JSON still shows counting misses with incomplete typed rows. Skip it if rules plus retrieval close that gap.

### 8. Docs-as-memory

**Optional.** Status: Not started.

**Goal.** Ingest this repo's docs as a deterministic Doc/Section/Symbol/ConfigKey graph linked to the existing File/Imports ingest. No LLM, no supersession, commit-stamped. Four query tools, flag `doc_tools` default off. This repo first. A second corpus waits until vector search can filter by repo.

**Spec.** [Docs as memory](docs/superpowers/specs/2026-12-03-docs-as-memory-design.md), which also records what code ingest already writes.

**Depends on.** Item 1 for the flag and the migration slot. Not on items 3–7.

**Exit.** `doc_config` for a fixture key returns the path and commit and does not return another repo's file or another owner's conversation row. A secret-like config value is absent from graph properties. No LLM call in the test.

**LOE.** L, 5–8 agent-days (estimate).

**ROI.** Not a MEM-8 category. It is the agent-facing replacement for grep over project docs, and it is the deterministic cousin of Cognee's code search (competitor doc §2.5). Contributor appeal is the ROI.

**Verdict.** Maybe. Worth it after the core track has a green harness. It does not move the 49 multi-session misses.

### 9. Phase 2 small models, one at a time, including the background curator

**Optional.** Status: Not started. Ship one model, measure, then the next. Do not land all five plus the curator in one PR.

**Goal.** Local models on the T1000 (4 GB) plus CPU, ONNX beside the existing nomic embedder, only for a step the rules lost. Order inside the item: router head (only if it beats item 5's keywords), salience head (only if it beats `_is_noise` without dropping short facts), GLiNER-small, MiniLM-L6 reranker, DeBERTa-v3-small NLI. `bge-reranker-v2-m3` is out of budget (568M parameters, Hub record cited in the Phase 2 note).

The background curator is part of this item. A local small model runs in GPU idle time and maintains a derived table that can be rebuilt: repair of orphans and broken rows (the #118 missing Turn vertices are the example, and that fix is **in review**, not done), typed facts ahead of a question, supersession marks, session and topic summaries, dedupe, and decay. Every derived row stores source turn ids and the rule or model version, summary plus hash only, no raw text. The job is idempotent and budgeted. It never runs on the live prompt path. Letta's sleep-time agents are the prior art and they use a general LLM (competitor doc §2.3). This curator does not.

**Spec.** [Phase 2 small models](docs/superpowers/specs/2026-12-03-phase2-small-models-design.md).

**Depends on.** Item 1 (batched writes, turn ids, flag off). Item 2 for the delta. Item 3 before GLiNER or the curator writes quantity rows. Item 5 before a learned router replaces keywords.

**Exit.** Per model, a `docs/evals/` JSON with device (`cpu` or `cuda`), p50/p95, RSS with nomic loaded, and the quality delta against the rule it would replace. A blank latency cell stays blank. The curator exit is a rebuild: delete the derived table, rerun, and the row count matches, with a test that a deleted source turn deletes its derived rows, and a test that prefetch does not call the curator.

**LOE.** XL, 8–15 agent-days (estimate) if every model and the curator ship. Each single model is closer to S–M (1–3 agent-days, estimate). GPU numbers are `not run` until a T1000 is on the harness.

**ROI.** Accuracy residue after items 3–6, plus a repair loop for broken graph rows. MEM-8 does not by itself justify five models. The curator is the expensive part and the one contributors will notice.

**Verdict.** Maybe. One model at a time, after the rule it replaces has a measured miss. The curator is Maybe even if one reranker is Yes later.

### 10. Remaining scale, safety, and governance

**Optional as a bundle.** Status: Not started. Poisoning, deletion/retention, and the contributor docs are the pieces that should move earlier if a public release is the goal. The 10M-turn test does not block them. Ray reorders; this note is a proposal inside the item, not a reorder.

**Goal.**

- Write throughput. Ray describes ingest as DB-write bound at about 600 s per question. That figure has **no source file in this repo**. Treat it as Ray's operating note until a profile log is committed. The work is batched writes and `COPY`, plus async graph and embed writes, behind the item 1 batch interface.
- HNSW tuning and owner partitioning, with a test at 10M turns. That corpus is `not run`.
- Live re-embedding tooling when `embed_model` changes. The manifest from item 1 already records the model version.
- A memory-poisoning guard on injected memories (the existing injection fence stays; this item adds a check the spec for it must name). No spec yet.
- Deletion and retention, with an owner-isolation test.
- Governance: `CONTRIBUTING.md` updated for the module process, and a short module-acceptance note (flag off, tests first, benchmark delta, next V number).

**Spec.** Graph-layer latency gates in [2026-11-14 graph layer](docs/superpowers/specs/2026-11-14-graph-layer-design.md) §6 and §9 for the 10k-turn budget. No spec yet for poisoning, retention, or the 10M test.

**Depends on.** Item 1 for batched writes and the manifest. Item 2 before any latency number is called an exit.

**Exit.** Separate, so a partial landing is honest:

- A profiled ingest of a named fixture reports seconds per question from that log. The 600 s figure is either confirmed there or replaced. Until then it stays unsourced.
- Owner-isolation test: owner B's delete does not remove owner A's rows.
- Poisoning fixture: an injected instruction in a stored turn does not break out of the memory fence (extend `tests/test_prompt_injection_safety.py`; do not claim it until that test exists).
- 10M-turn p95 is `not run` until the corpus and the hardware are named in the report.
- `CONTRIBUTING.md` describes the module flag, the eval DSN rule, and who merges.

**LOE.** XL, 8–15 agent-days (estimate) for the whole bundle. The isolation test and CONTRIBUTING paragraph are S (1–2 agent-days, estimate) by themselves.

**ROI.** Scale and public-repo trust, not the MEM-8 49 misses. Poisoning and deletion are the ROI that matters before other people run this.

**Verdict.** Maybe for the bundle. Yes for the isolation test and the CONTRIBUTING update when Ray wants a public tree. No for blocking the core track on a 10M corpus that does not exist yet.

## In review, not done

**#118 agtype parameter binding.** Branch `cursor/fix-118-agtype-param-binding-b914` is on origin at `a34ae72` (ls-remote, 2026-12-03). Ray has not merged it. MEM-8 said 1,587 of 5,047 turns containing `$` lacked a Turn vertex. That count was not re-queried. The landing gate counts embeddings, not Turn vertices, until this merge and a re-ingest. The curator in item 9 may repair leftovers. It does not replace the fix.

## Backlog

Unordered. Each line is optional. LOE is an estimate. None of these are started by an agent unless Ray pulls one up.

| Item | LOE (estimate) | ROI | Verdict |
|---|---|---|---|
| Branded CLI installer in an isolated venv | M, 2–4 agent-days | The front door. It must read and write the item 1 manifest, so it waits on that item. | Maybe |
| Repo cleanup and folder reorg | S–M, 1–3 agent-days | Agent navigation. `format_injection` is defined in `provider_helpers.py` and the served prefetch comment only mentions it as a revert. Confirm no other caller before deleting. | Maybe |
| Docs consolidation | S–M, 1–3 agent-days | One map of which spec is current. `docs/README.md` already warns that archived plans are not status. | Maybe |
| Spec 7 PR, rebase `wip/spec7` | S, 1–2 agent-days | Session task splitting for `work_item` ([dev spec](docs/hermes-memory-dev-spec.md) Spec 7). Not a MEM-8 lever. `wip/spec7` was **not** on origin at ls-remote on 2026-12-03. Find the branch before rebasing. | Maybe |
| G5 hand check of about 30 items | S, about 1 agent-day plus Ray's review | Work-memory gate in the dev spec. The "about 30" is Ray's count, not re-counted here. | Maybe |
| BEAM benchmark, 1M–10M tier, after LongMemEval | L, 5–10 agent-days | Scale. No BEAM number from this session. Do not start before the 500 finishes and item 2 exists. | Maybe |
| #127 review nits | S, 0.5–1 agent-day | Unknown until the review is re-read. Do not invent the nits. | Maybe |
| Code-review findings: dual graph-path write tax and drift; query-time entity linking misses | M, 2–4 agent-days | Write cost and hybrid linking. The served path still sets graph paths to `[]` (`provider.py`). Measure the write tax before deleting a writer. | Maybe |
| Backup hygiene | M, 2–4 agent-days | Restores and embed config. See the verification notes under this table. | Maybe |
| `legacy/scripts/graph_extractor.py` dollar-quoting | S, 0.5–1 agent-day | Same class of bug as #118, in a legacy script. It builds `$$` Cypher and escapes quotes itself (`graph_extractor.py` around the `cypher(` calls). Not on the live provider path. | Maybe |
| Stop inlining strings in `age_props` | S–M, 1–2 agent-days | `age_props` (`age_cypher.py`) still interpolates values into Cypher via `age_str`, which does escape `'` and `$`. The parked work is parameters, not "there is no escaping." | Maybe |
| MERGE of an undeclared label creates the vlabel | S, 0.5–1 agent-day | `docs/age-quirks.md` says labels must be pre-declared. Ray reports MERGE of an undeclared label creates the vlabel anyway. Reproduce on an `*_eval` database before changing the doc or the code. | Maybe |
| Contributor on-ramp | M, 2–3 agent-days | Vision note: compute-aware memory, small models first, local-first. One-command benchmark reproduction. Good-first-issues cut from these specs. Public appeal. | Yes, after item 2 has a command worth reproducing |
| Public roadmap | S, under 1 agent-day | This file, after Ray's edits. Do not publish a second roadmap. | Yes, as an edit of this file |

**Backup-hygiene notes, so the next agent does not "fix" the wrong bug.**

- `pg_dump` restoring AGE with a stale namespace OID: Ray's report. Not re-tested here. No source file.
- HTTP embed path and nomic prefixes: `Embedder.embed_texts` applies `_nomic_prefix` to the payload before the local/HTTP split (`src/hermes_memory/embed.py`). On this branch the HTTP request receives the prefixed string. Re-read that function before patching. If a caller bypasses `embed_texts`, name that caller.
- `dotenv_paths` and `HYBRID_AGE_EMBED_URL`: `load_dotenv_files` does `setdefault` for every key that starts with `HYBRID_AGE_` (`config.py`). That includes `HYBRID_AGE_EMBED_URL`. Reproduce the miss (which file, which profile) before changing the loader.

## Open decisions

Ray decides these. Agents do not pick a default and call it decided.

1. Landing gate: count embedded turns (`embedding IS NOT NULL`), or Turn vertices? The retrieval spec uses embeddings because #118 is unmerged. Vertices would fail a database that search can already use.
2. Baseline `min_similarity`: 0.58 is the code default (`config.py`). 0.55 was the in-progress run's user config (MEM-8). The harness must set the value explicitly. Which one is the baseline row?
3. May a query-time model on a counting question exceed the 300 ms prefetch budget? Item 7 assumes yes, as a separate arm, not as the default path. The Nov 14 graph-layer spec says the model stays off the prompt path.
4. Typed-fact rules: does a bare `$` mean USD, and is "three times" one row with `count_value = 3`? The typed-fact spec drafts yes to both. That draft is not a decision.

## Honesty log

- Finished LongMemEval-S accuracy on all 500: `not run`.
- Ingest seconds per question: `unknown` in-repo. Ray's ~600 s note is unsourced until a log is committed.
- T1000 latencies for GLiNER, MiniLM, and DeBERTa: `not run`.
- Dollar costs of ablation arms: `unknown`.
- LOE ranges in this file: estimates, 2026-12-03, from the size of the specs. They are not velocity data.
