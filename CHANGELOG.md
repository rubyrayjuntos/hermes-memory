# Changelog

All notable changes to this project will be documented in this file.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [SemVer](https://semver.org/).

## [Unreleased]

Sprint 4 (**partial**: typed quantity facts, date_diff-only aggregate injection; ROADMAP item 5), behind a new flag that defaults **off**: `quantity_aggregate: false`. With the flag off, prefetch output is byte-identical to the Sprint 3 reference on all 500 LongMemEval questions (`off_pre.byte_identical_to_reference` 500/500 in [`2026-12-11-sprint4-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json)). Defaults are unchanged: `retrieval_mode` vector, `vector_k` 12, injection cap 1080, `min_similarity` 0.58, `tiered_injection` true.

### Added
- **Typed quantity rows (V26).** Migration `V26__quantity_span.sql` adds the owner-scoped `quantity_span` table: one event row per counted, priced or timed mention, with `count_value`, `amount`, `unit` (`count`, `usd`, `hour`, `minute`, `day`, `week`), `currency`, `event_date`, a summary of at most 160 characters and its SHA-256 (no raw turn text). The unique key includes the span and the slice offset, with `NULLS NOT DISTINCT`, so two separate "$15 on coffee" events stay two rows (`tests/integration/test_quantity_span.py::test_two_distinct_15_dollar_events_do_not_collapse`). `claims` gains `amount`, `unit` and `currency`, and the verbs `amount_is` and `count_is` are seeded for state quantities ("my budget is $500", "I have 3 bikes").
- **Rules extraction, no model per turn** (`src/hermes_memory/quantities.py`, `store_quantities.py`). With the flag on, the rules publish writes quantity rows for user turns. Versioned separately as `QUANTITY_RULES_VERSION = "1"` with extractor `rules_quantity`, so the existing claim `RULES_VERSION` does not change. Bounds ("over $1,000", "at least"), negated, modal, question (unless the number sits in a first-person past clause), rate ("a week", "$20 apiece" with no quantity) and relative ("ago") numbers abstain. Approximations ("around 70 hours") are stored as stated. A unit price with a stated quantity ("sold 20 at $7.5 each") is one total.
- **SQL aggregate in prefetch.** A keyword router (count, sum, date_diff, latest, else lookup) runs owner-scoped SQL and puts one `<aggregate .../>` line at the top of the memory block. The line comes out of the 1080 cap; the cap does not grow. A miss reports `value="none" note="no stored quantity"` and never a zero. Router errors and timeouts fall back to today's block. Aggregate SQL p95 1.29 ms over 65 calls (gate 40 ms), from the exit JSON.
- **`scripts/quantity_backfill.py`**: rules backfill for an eval database only. It refuses ports 5450 and 5452 and any database name without an `_eval` segment, and writes counts-only JSON.
- **Exit runner** `docs/evals/longmemeval/500_run/scripts/lme_quantity_exit.py` (free, no model calls) and a `quantity_aggregate` arm in `scripts/eval_sweep_arms.py` for the paid judged run.

### Decisions you can override
- A bare `$` is USD.
- "once", "twice", "three times" make one row with `count_value` 1, 2 or 3, not that many rows.
- The flag gates both the write path and the read path, and it defaults off. Spec 3.4 said the router ships on; the ROADMAP says the flag stays off until the exit file shows no category regression. The judged all-routes run regressed multi-session (19/32 → 16/32), so only date_diff injects.
- Item match is token overlap with naive singular/plural, not `pg_trgm`.
- The router was tightened after the first 500-question pass, as spec 3.4 allows: it routed 255 questions with 3 exact SQL matches (local trace `sprint4-eval/artifacts/lme_traces/quantity_on.v1router.jsonl`, not committed). Comparisons ("how much more", "save"), rates, "ago", "most recent", month and year units, and distinct-thing counts now go to lookup. `count` needs "how many times". "How long" needs a total cue and reports in the largest stored unit. `date_diff` needs two named events.

### Scope at HEAD: partial, date_diff-only injection
- Exact SQL match at HEAD: **9/65** routed questions, date_diff only (9/16). 19/65 is the all-routes figure in `previous_run`. The count/sum/duration/latest exit is open (ROADMAP item 5b).

### Only date_diff injects (after the judged run)
- **`quantity_aggregate_routes`** (default `["date_diff"]`). With `quantity_aggregate` on, only the listed routes add an `<aggregate/>` line; count, sum and latest keep today's prefetch bytes. Their router, SQL and rows stay in place, so listing them (for example `[date_diff, sum]`) turns them back on. The judged run had found sum_duration 10 -> 8 and sum_money 12 -> 11 correct. Tests: `test_quantity_aggregate_routes_defaults_to_date_diff_only`, `test_quantity_aggregate_routes_reads_from_yaml_and_drops_unknown`, `test_quantity_aggregate_routes_reads_a_comma_string`, `test_disabled_routes_issue_no_aggregate_and_match_flag_off` (4 questions), `test_date_diff_still_injects_by_default_when_the_flag_is_on`, `test_enabling_count_route_restores_its_line`.
- **Free verification** (exit JSON, `judged_accuracy_flag_on.derivation`): of the 65 changed questions, the 49 non-date_diff questions are byte-identical to flag off (49/49), and the 16 date_diff questions are byte-identical to the judged flag-on run at 08a2589 (16/16). With the flag on, 16 of 500 questions now change, all date_diff. Flag off before backfill is still 500/500 byte-identical to the Sprint 3 reference; retrieval completeness is unchanged (353/500).
- **Derived judged result, derived from existing judgments via the 49/49 + 16/16 byte-identity checks, not a fresh judged run:** flag on **43/65** against 41/65 flag off on the same 65 questions (2 gained, 0 lost). By type, flag off then derived flag on: knowledge-update 7/9 then 7/9, multi-session 19/32 then 19/32, single-session-assistant 1/1 then 1/1, single-session-user 2/3 then 2/3, temporal-reasoning 12/20 then 14/20. No category drops.

### Sprint 4b (ROADMAP item 5b): rules v2 precision pass (steps 1 and 2 done, free; judged step 3 not run)
All numbers from [`2026-12-12-sprint4b-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-12-sprint4b-quantity-exit.json). "Before" is `previous_run` in the same file: the Sprint 4 all-routes run, f4c74d1. The default stays `quantity_aggregate_routes: [date_diff]` until a judged run shows no question type dropping.
- **Inject nothing rather than a wrong total.** `select_rows` in `quantities.py` keeps a row only when its item words or summary hold two of a named item's words (one for a one-word item). A trailing "for X" or "at X" phrase is context and never counts as a match ("cashback at the store" no longer sums the grocery spend). A count or sum abstains when one named item ("A and B") has no row, or when a total over several things ("in total", "combined", "across all") rests on one row. A count, sum or latest miss now injects nothing (flag-off bytes) instead of the `no stored quantity` line; a date_diff miss keeps the line. Tests: `test_select_rows_*` (5), `test_a_sum_miss_injects_nothing_and_matches_flag_off`, `test_a_two_item_total_abstains_when_one_item_has_no_rows`, `test_a_row_naming_only_the_context_is_not_summed`.
- **Dedupe.** Running totals are ordered by the stated date before the session time. An event with the same value and item as the kept running total collapses into it. "last time" is a recap cue.
- **Rules v2 (`QUANTITY_RULES_VERSION = "2"`), event rows only; state claims keep v1 rules.** "used to", "each time" and "can" make a number a habit or a plan, not an event. "in the last six weeks" is a window, not a duration. Router: "exceed" questions go to lookup, and "total number of days" is a duration sum. Eval backfill: 5,540 event rows (5,809 before). State claims unchanged: 124 current.
- **Per-kind sum routes.** `quantity_aggregate_routes` also accepts `sum_money` and `sum_duration`; `sum` still enables both.
- **Exact SQL match per route, before → after** (`previous_run.aggregate_routes` → `aggregate_routes`). Injected-but-wrong is a nonempty aggregate that does not match gold. count 1/7 → 2/7 (injected-but-wrong 3 → 1). sum_money 6/16 → 7/15 (8 → 1). sum_duration 1/17 → 3/17 (11 → 1). latest 2/9 → 2/9 (2 → 2). date_diff 9/16 unchanged. Route membership moved by one question each way: "total number of days" now routes to duration, and "exceed my target" goes to lookup. The 3 remaining count/sum misses: one money total that is missing two events, one "10-12 hours" stored as 12, and one "twice" answer that the gold parser cannot score.
- **Flag off** is 500/500 byte-identical to the Sprint 3 reference (`phases.off_post`). Under the proposed arm (`proposed_arm.trace_check`), all 436 lookup and 9 latest questions inject the flag-off bytes. All 16 date_diff questions inject the bytes of the judged Sprint 4 date_diff run. 15 count/sum questions change: 9 have bytes identical to the judged Sprint 4 all-routes run, and 6 have new bytes.
- **Eval harness.** New `quantity_aggregate_4b` arm (routes date_diff, count, sum_money, sum_duration). New `lme_quantity_exit.py run --routes`. The summary now reports `injected_but_wrong` per route.
- **Judged run (step 3): not run.** 6 new-bytes questions, estimate $0.0313 at $0.005219 per question (`judged_accuracy_flag_on`). It needs Ray's go.

### Follow-up fixes (after review)
- **Double counting.** V26 `quantity_span.mention` (`event`, `recap`, `running_total`) is set by the rules. At aggregate time (`collapse_restatements` in `quantities.py`): the latest running total of a unit ("six times now", "so far", "a total of") replaces earlier rows of that unit, and later plain events add to it; a recap ("recently", "like I said", "remember") or a mention with the same explicit date, with the same unit, value and item, collapses into the kept event. Two plain undated mentions still count twice (`test_two_distinct_15_dollar_events_do_not_collapse`). Rows are never deleted for this. Tests: `test_restated_event_across_sessions_counts_once`, `test_running_total_counts_take_the_latest`, `test_a_recap_of_the_same_item_and_amount_collapses_into_the_event`, `test_same_explicit_date_same_amount_same_item_is_one_event`, `test_two_plain_identical_events_both_count`, `test_running_totals_keep_the_latest_and_later_events_only`.
- **Sparse rules.** Approximations stored; first-person past clause inside a question; "a week and a half", "two and a half weeks", "half an hour"; unit price times a stated quantity; the item borrows earlier clauses and the previous sentence; generic verbs ("remember", "costed") dropped from items; "last Tuesday" dates; wider state counts ("I've got 1250 followers", "I'm now at 600 followers", "reached 500 followers"). The item match also accepts two shared summary tokens.
- **date_diff from the named turns.** The router keeps the two event phrases; prefetch embeds them and `Store.date_diff_from_turns` takes, per phrase, the owner-scoped nearest user turns (top 12) and the one that names the event, then reads a date phrase in that sentence or the turn timestamp. Turn text is read in memory only. Falls back to quantity rows without an embedder. Tests: `test_date_diff_reads_turn_dates_when_the_turns_carry_no_number`, `test_event_date_from_turn`, `test_date_diff_embeds_the_two_event_phrases_and_reads_turn_dates`.
- **Harness.** `lme_generate_tiered.py --qids-file` answers only listed question ids; the exit runner times `date_diff` and embeds the previous run's counts (`previous_run`).

### Exit numbers (all from [`2026-12-11-sprint4-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json); "before" is `previous_run` in the same file, commit cf9d596)
- Rules backfill of `hermes_memory_eval_lme500_v25` only: event rows 4,629 before, 5,809 after; turns with quantities 3,822 before, 4,766 after; state claims written 79 before, 137 after (124 current). 117,756 user turns scanned, 21.3 s.
- Flag off before backfill: 500/500 byte-identical to the Sprint 3 reference. Retrieval completeness is unchanged in every phase: 353/500 all gold sessions injected, coverage 0.706, mean session recall 0.8316, mean turn recall 0.6992.
- All-routes exact SQL match (review-fix run, **not HEAD**; `previous_run.aggregate_routes`): routed 65 (count 7, sum_money 16, sum_duration 17, date_diff 16, latest 9). Before then after the review fixes: sum_money 3/16 then 6/16, count 0/7 then 1/7, sum_duration 0/17 then 1/17, date_diff 0/16 then 9/16, latest 0/9 then 2/9; total 3/65 then 19/65.
- **At HEAD (date_diff-only injection), exact SQL match is 9/65 routed questions, all date_diff (9/16)** (top-level `aggregate_routes`). Dormant routes, all-routes figures: count 1/7, sum_duration 1/17, sum_money 6/16, latest 2/9.
- Aggregate statement p95 5.81 ms over 65 calls (date_diff p95 6.54 ms, two ANN queries; others under 1.6 ms); gate 40 ms.
- Flag-off Sprint 3 judged correct on the 65 changed questions: 41/65 (knowledge-update 7/9, multi-session 19/32, single-session-assistant 1/1, single-session-user 2/3, temporal-reasoning 12/20).
- Judged answer accuracy, **all routes injecting** (08a2589, approved by Ray, card t331s1225): **40/65** on the 65 changed questions, against **41/65** flag off (Sprint 3 gpt-4o judgments). Paired: 2 gained, 3 lost. By type, flag off then flag on: knowledge-update 7/9 then 7/9, multi-session 19/32 then 16/32 (**regression**), single-session-assistant 1/1 then 1/1, single-session-user 2/3 then 2/3, temporal-reasoning 12/20 then 14/20. By route: date_diff 9 then 11, sum_duration 10 then 8, sum_money 12 then 11, count 5 then 5, latest 5 then 5. Two flag-on answers were empty after 5 attempts and are scored wrong; both were already wrong flag off. Spend from the ledgers: answer $0.28783 (65 calls, `anthropic/claude-sonnet-5`), judge $0.036775 (63 calls, `openai/gpt-4o-2024-08-06`), total **$0.324605**. The flag stays off.

## [1.2.1] - 2026-12-10

Sprints 2 and 3, shipped together. Sprint 2 (the modules page, #147) was planned as `v1.2.0`; no `v1.2.0` tag was cut, so Sprint 2 ships in this `v1.2.1` tag with Sprint 3. Defaults for `retrieval_mode` (`vector`), `extract_mode` (`rules_only`), and `tiered_injection` (true) are unchanged, `vector_k` stays 12, the injection cap stays 1080, `min_similarity` stays 0.58, and `GRAPH_EXPLORER_EXPERIMENTAL` stays false. The LongMemEval-S 500 baseline on the V25 eval database is **0.662 (331/500)**, judged by `openai/gpt-4o-2024-08-06` ([`2026-12-08-sprint3-baseline-gpt4o.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json)). Judged by `openai/gpt-4o-mini`, the baseline is 0.662 (331/500), `vector_k_48` is 0.664 (332/500) and `hybrid` is 0.070 (35/500) ([`2026-12-08-sprint3-sweeps-mini-baseline.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json)). `vector_k_24`, `cap_2000`, `cap_4000` and `combined_k48` are **not run**.

### Added
- **#147 — Sprint 2 modules page reads the module manifest (item V).** `GET /api/librarian/modules` loads `modules/*/manifest.yaml` through `hermes_memory.module_manifest.load_manifest`, quotes `resources`, `external_inference` and `data_exposure` from the manifest, and counts rows (read-only `count(*)`) in each enabled module's own table. Manifest errors are returned, never replaced by fixture numbers; the labelled fixture stays behind `HERMES_MEMORY_MODULES_FIXTURE=1`. The Graph Explorer Modules tab renders a panel only for enabled modules. Tests: `tests/test_module_view.py` and the `*_eval` integration test `tests/test_module_view_rows.py`. Design: `docs/superpowers/specs/2026-12-04-sprint2-modules-visualizer-design.md`.
- **#149 — fast LongMemEval ingest path (eval harness only).** Fixes an undefined `DATASET_PATH` crash in `lme_full_ingest.py`. Adds a resumable embedding cache keyed by a hash of the model and payload (no text stored, gitignored), `--shards K --shard-index i` with per-shard checkpoints and `--merge-shards K`, per-stage profiling (`--profile`), and an extraction drain gate (no live extract jobs and no grounded claim missing `fact_vec`). No `src/` changes.
- **#150 — CPU-only live embeds in shard mode, GPU cache build step, and drain diagnostics (eval harness only).** `--live-embed-device {cpu,auto}` defaults to `cpu` when `--shards` is above 1, and shards require `--embed-cache`. Adds a cache coverage preflight, per-question drain, queue and extraction wait timings, failure reason codes, and an early `extraction_stuck` failure when the missing-vector count stops changing.
- **#151 — shared GPU embed server, live-embed memo, and CUDA/CPU parity check (arm C3, eval harness only).** A shared GPU embed server serves the live embeds of the sharded ingest, a live-embed memo avoids repeat embeds, and a parity check compares CUDA and CPU vectors. The RUNBOOK gains arm C3.
- **#155 — Sprint 3 fixed retrieval sweep arms (harness only, no default changes).** `scripts/eval_sweep_arms.py` holds the arm table and the per-arm summary writer; `lme_generate_tiered.py --arm` and `lme_judge.py --arm` run one arm answer-only against the ingested eval database. Arms, one factor from the `tiered_on` baseline (`vector_k` 12, injection cap 1080, `retrieval_mode` vector, `min_similarity` 0.58): `vector_k_24`, `vector_k_48`, `cap_2000`, `cap_4000`, `hybrid` (skipped and recorded when the database has 0 claims rows), and `combined_k48`. `tiered_off` is the existing condition. Each arm has its own trace, judge file and spend-cap ledger. `python -m scripts.eval_sweep_arms summarize` writes one JSON with gold-session coverage, accuracy by question type, tokens, prefetch p50/p95 and cost, or `not measured yet`. Cap arms above 1200 raise `INJECTION_HARD_CAP` inside the harness process only. Tests: `tests/test_eval_sweep_arms.py` (no network, no database, no dataset text). No accuracy or dollar figure is claimed.
- **#156 — Empty answer replies no longer stop the 500-run, and the judge model is selectable (harness only).** `lme_openrouter_client.py` retries an empty reply (HTTP 200 with `content: null`, `""` or no choices) within its bounded attempts and then returns a marked empty result instead of raising. The generators record the question as a failed answer (`answer_failed: true`, `answer_error`), the judge records it wrong without spending a judge call, and the sweep summary counts it in `answer_failed` and scores it wrong. `lme_judge.py --judge-model` / `LME_JUDGE_MODEL` choose the judge (default `openai/gpt-4o-2024-08-06`); a non-default judge writes `lme_judged/<namespace>__judge-<slug>.jsonl`. `eval_sweep_arms summarize --judge-file-model` reads those files. Tests: `tests/test_lme_empty_reply_judge_model.py`.

### Fixed
- **#152 — Per-turn writes slowed down as the graph grew (sequential scans).** Migration `V25__age_hot_path_indexes.sql` indexes what each turn write runs: an `id(v)` expression index on every AGE vertex label (the edge MERGE endpoint lookup, which read every row of `Turn` and `Session` per edge), `start_id` / `end_id` / `id` on every edge label (`NEXT`, `IN_SESSION` and `ABOUT` had none), a partial `durable_job (kind, attempts)` index for `job_claim`'s fail-out update, and `conversations (agent_identity, session_id, ts, id)`. It creates the runtime labels when missing and ANALYZEs every label table. `docs/ops/v25_explain_hot_path.psql` (read-only EXPLAIN) and `docs/ops/v25_indexes_concurrently.psql` (the same indexes with `CONCURRENTLY`, for an eval database only) are included. A clean full C3 rerun with V25 from the first question finished in `TIME_FULL_C3_V25 real=7402.552` s (~2 h 3 m, 121.6 to 122.6 ms per landed turn). That is the ingest timing baseline; see `docs/evals/longmemeval/500_run/RUNBOOK.md`.
- **#155 — Setup schema showed `tiered_injection` default `false`.** `CONFIG_SCHEMA_FIELDS` now says `true`, the dataclass default since Gate G8 (2026-11-25). Test: `tests/test_config_tiered_schema_default.py`. The stale "Off (default)" comment in the tiered-off branch of `prefetch` in `provider.py` is not touched here.

### Changed
- **#153 — Docs: full C3 LongMemEval ingest results.** `docs/evals/longmemeval/500_run/RUNBOOK.md` gains a section with the measured numbers from the full 500-question C3 ingest on the T1000:
  - 500/500 questions, `failed_count` 0 on all four shards.
  - `real=41889.71` s, about 11.6 h.
  - 690.2 to 697.8 ms per landed turn per shard.
  - VRAM flat at 1107 MiB; embed server `failed_texts` 0.
  - Cache build: 186,601 texts, plus the manual recovery from a CUDA OOM.

  The run is mixed pre/post V25: the indexes were built concurrently at about question 96 to 100, and ms/turn fell from as much as 1,934 to about 161. The section also covers EXPLAIN timings before and after, why the 8-question profile could not predict scaling, and the open items. Every number cites its source file on Ray's machine. Only summary numbers are committed. A later clean V25 rerun replaced the "target not demonstrated" note; see the entry below.
- **#154 — Docs: clean V25 LongMemEval ingest is the timing baseline.** `docs/evals/longmemeval/500_run/RUNBOOK.md` gains a section for the 2026-12-05 clean full C3 run on a fresh `hermes_memory_eval_lme500_v25` database, with V25 in place from the first question:
  - 500/500 questions, `failed_count` 0, shards exit 0.
  - `TIME_FULL_C3_V25 real=7402.552` s, about 2 h 3 m (about 5.7× shorter than the mixed run's `real=41889.71` s).
  - 121.6 to 122.6 ms per landed turn per shard; `graph_flower` 65.12 to 65.91 ms/turn (down from 632.9 to 640.4).
  - VRAM 1107 MiB; embed server 142,633 requests, `failed_texts` 0; cache `missing` 0.
  - Per-question ms/turn still grows with database size (first-eight mean 79.5–82.9, last-eight mean 160.5–162.4).
  - Empty-dump sha256 `5bc7076f9a2eb0299bf1c820677495c4264920ba588fbb46d14d82a2f3c8c797`; database size after ingest 8,858 MB.

  The launch recipe now sets `HERMES_HOME` to an empty directory so `~/.hermes/config.yaml` cannot point the harness at production (the harness refused port 5452 before any connection), adds the CUDA library directories to `LD_LIBRARY_PATH` for the embed server only, and launches long jobs with `nohup setsid`. Ray accepted the ~2 h 3 m result as the ingest timing baseline. QA and accuracy on this ingest are not measured yet. Every number cites its source file on Ray's machine. `ROADMAP.md` records the baseline and marks the 2 h ingest target met.
- **#157 — Docs: Sprint 2 and Sprint 3 wrap-up.** Commits the Sprint 3 baseline (judged by `openai/gpt-4o-2024-08-06` and by `openai/gpt-4o-mini`) and the `vector_k_48` / `hybrid` sweep summary (gpt-4o-mini judged) under `docs/evals/longmemeval/500_run/artifacts/committed/`: [`2026-12-08-sprint3-sweeps-mini-baseline.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json) and [`2026-12-08-sprint3-baseline-gpt4o.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json). Updates the Sprint 2 and Sprint 3 statuses and the honesty log in `ROADMAP.md`. Only summary numbers are committed. No default, `src/`, or version change.


## [1.1.0] - 2026-12-04

Sprint 1 (Horizon II, the platform). Defaults for `retrieval_mode` (`vector`), `extract_mode` (`rules_only`), and `tiered_injection` (true) are unchanged, and `GRAPH_EXPLORER_EXPERIMENTAL` stays false. Every new module ships turned off: `enabled` defaults to false. **The LongMemEval-S 500 re-run on v1.0.2 has not been run** (it needs Ray's Quadro T1000 and about 20 hours of ingest). The harness and runbook are in this release; a finished accuracy score is **not run**, and every accessibility metric (peak RAM, peak VRAM, call counts) is **not measured yet**. The target date for v1.1.0 was Tue 22 Dec 2026. It is cut early because the three lanes were green and reviewed.

### Added
- **#146 — module manifest loader and the default-off reference module.** `src/hermes_memory/module_manifest.py` reads the field contract in `docs/superpowers/specs/2026-12-04-module-manifest-contract.md`. `modules/reference` is the copyable reference module, with `enabled: false`. `hermes-memory-doctor` (`src/hermes_memory/module_doctor.py`) prints RAM, VRAM, and what leaves the machine from the manifest, and reports drift when an applied module table is missing. The reference table is `modules/reference/migrations/V1__reference_note.sql`. It is applied only when the module is enabled, recorded in `migration_history` as `module:reference:V1`, and is not in the core `sql/migrations` chain, so a core migrate with the module off creates no `reference_note` table. Resource figures are not measured yet.
- **#145 — answer-only eval harness and v1.0.2 LongMemEval re-run prep.** `scripts/eval_answer_only.py` refuses ports 5450 and 5452 and any database that is not an `*_eval` database, checks the landing gate (`embedding IS NOT NULL`) before any answer call, and uses `min_similarity` 0.58 for the baseline. `scripts/eval_rerun.py`, `docs/evals/longmemeval/500_run/RUNBOOK.md`, and a pinned `config.json` (v1.0.2, database `hermes_memory_eval_lme500_v102`) prepare the re-run on Ray's machine. Committed artifacts hold judgments, metrics, and traces with turn ids, hashes and summaries, never raw haystack text. A manual live-smoke workflow (`.github/workflows/eval-live-smoke.yml`) calls no hosted model. The 500-question re-run was not executed: its result is **not run**.
- **#144 — release check.** `scripts/release_check.py` refuses a `v*` release unless the version sites match, `CHANGELOG.md` names every merged pull request since the previous tag, the seven required check runs are green on the commit, `tests/test_release_wording.py` passes, the README front door and pin match, the tag does not already exist (or was not moved), and the default flags are unchanged. A `v*` tag push runs it before the GitHub Release step, and the **Release check** workflow (`.github/workflows/release.yml`, `workflow_dispatch`) runs it in `pre-tag` mode without creating a tag. Adds `RELEASING.md`, a sprint-release checklist issue template, and CODEOWNERS entries for the release files.
- **#143 — owner-isolation test and contributor onboarding.** `tests/integration/test_owner_delete_isolation.py` plants two owners in one session and checks that owner B's delete leaves owner A's rows. No cross-owner delete turned up. `CONTRIBUTING.md` and `docs/contributing/adding-a-module.md` say how to add a module without editing the core.

### Changed
- **#142 — docs.** Records v1.0.2 and the Sprint 1 work order in `ROADMAP.md`.
- **#146 / #145 — wheel and static release gate.** The wheel bundles `modules/reference` (`setup.py`) and installs the `hermes-memory-doctor` entry point (`pyproject.toml`). `scripts/release_gate.py` stages `modules`, `RELEASING.md` and `.gitignore` so the static gate sees them.

## [1.0.2] - 2026-12-04

Patch on top of 1.0.1. Defaults for `retrieval_mode`, `extract_mode`, and `tiered_injection` are unchanged. No finished LongMemEval-S 500 score is in this release.

### Added
- **#130 — public roadmap and gap-area specs.** `ROADMAP.md` is the release train. Design notes cover typed quantities, an answer-only retrieval ablation, lexical and temporal retrieval, docs-as-memory, a competitor comparison, and Phase 2 small models. LOE figures are estimates. MEM-8 numbers stay Ray's in-progress pass, not a finished score.
- **#131 — free release CI.** Jobs `wheel (clean venv)`, `schema (fresh AGE)` (migrations from zero, upgrade from tag `v1.0.1`, and rollback), and `release gate (static)` run on pull requests, pushes to `main`, and `v*` tags. The `release` job attaches `dist/*.whl` from the clean-venv job. It does not publish to a package index.
- **#137 — LongMemEval-S harness.** `docs/evals/longmemeval/500_run/` runs 500 questions in four conditions on an `*_eval` database. Ingest stamps each turn with the benchmark haystack date via `sync_turn(captured_at=)`. The snapshot committed with that PR is in progress (`no_memory` 500/500, `full_context` stopped at its spend cap at 35/50, tiered conditions partial). Those partial figures live in that directory's README and are not a finished 500 score.
- **#138 — `hermes-memory-install` is the single front door.** After the installed database is up, it installs the package into `~/.hermes/hermes-memory/venv` using the wheel's declared dependencies (no apt package for `fastembed`, and no `--break-system-packages`) and wires the setup skill through `skills.external_dirs`. A second run does not duplicate that entry. `hermes-memory-uninstall --force` still deletes the database volume; `--force --keep-db` keeps it, and both remove the venv and skill wiring. `hermes-librarian-install` and `hermes-librarian-uninstall` are aliases of those two commands.
- **#139 — weekly branch cleanup.** `.github/workflows/branch-cleanup.yml` reports merged remote branches. Deletion runs only on a manual dispatch that asks for it, or when `BRANCH_CLEANUP_DELETE` is true. `wip/*`, `release/*`, `gh-pages`, protected branches, open pull requests, `main`, and tags are not removed.
- **#140 — principles, module manifest contract, and accessibility metrics.** `PRINCIPLES.md` states seven principles. `docs/superpowers/specs/2026-12-04-module-manifest-contract.md` is the field list; the loader does not read it yet. `docs/evals/accessibility-and-efficiency.md` names the metrics a later run must record. Every metric on that page is not measured yet. The roadmap gains three horizons and a readiness rule, and pulls the reference module and contributor onboarding into Sprint 1. Dates do not move.

### Changed
- **#132 — release wording.** `RELEASE_CRITERIA.md` no longer says `v1.0.0` closed the MVP bar or that the tree is still Alpha `0.9.0`. `OC-MVP-3` and `OC-MVP-4` stay Open. The README names the CI `release` job rather than a CD workflow. Upgrade help, the librarian skills, and `ui/graph-explorer` follow `pyproject.toml`.
- **#136 — docs pass.** The README quickstart, the default / opt-in / experimental feature list, and the description of answering as vector retrieval with the graph off the prompt path. Roadmap and contributing are linked from the top. Tiered-injection tables moved to `docs/evals/README.md` with the same figures and the same JSON sources. `CONTRIBUTING.md` points at `ROADMAP.md` and at the existing `good first issue` / `help wanted` labels.
- Uninstall commands are separate alternatives, with an explicit warning that `--force` without `--keep-db` deletes the database volume.
- **#135 — Graph Explorer inside Hermes is experimental and off by default.** The sidebar page (`desktop-plugins/graph-explorer/`) loads a notice and does not embed `http://127.0.0.1:7890/api/librarian/explorer`. Hermes blocks that address on the `@url` accessor (`Blocked: URL targets a private or internal network address`). This change does not relax that guard. Opt in with `localStorage.setItem('hermes.graphExplorerExperimental', '1')`. The browser inspector is unchanged. `GRAPH_EXPLORER_EXPERIMENTAL` stays false.

### Fixed
- **#133 / #118 — graph text containing `$` is bound as an agtype map** instead of dollar-quoted interpolation. The issue is closed.
- **#134 — cold-start prefetch.** The first prefetch after `initialize` no longer spends `prefetch_timeout_s` (still 2s) on a cold ONNX embedder load or a first database touch. Init starts the embedder load alongside database setup, then warms one pool connection and one vector probe before returning. A timed-out prefetch is logged and counted (`prefetch_timeouts`, `last_prefetch_outcome="timeout"`) instead of looking like an empty recall. Warm-up timings are logged as `embed_s`, `db_s`, and `blocked_s`. The 2.0–3.3 s and 0.13–0.49 s cold-start figures stay Ray's 1 Dec 2026 traces. They are not a file in this repo.

## [1.0.1] - 2026-11-28

### Fixed
- **#123 — the per-turn noun label lookup scanned the entire `noun` table.**
  `fetch_noun_labels()` ran an unscoped `SELECT label FROM noun` on every
  turn, so cost grew with total nouns stored, not with the current turn.
  Replaced with `candidate_label_slugs()` (computes the current turn's
  candidate slugs with no DB access) + `Store.fetch_noun_labels_for_slugs()`
  (`WHERE slug = ANY($1)`, backed by a new `idx_noun_slug` index). A
  20-question growth check after the fix, ingested into one continuously
  growing database (14,576 noun rows by the end), showed a flat
  seconds-per-turn curve (mean 301.6ms, stdev 14.6ms, weak r=0.45 vs.
  cumulative rows) — the fix holds as the table grows.
  - `noun.slug` (migration `V24__noun_label_slug_index.sql`) is a plain
    column, not SQL-`GENERATED`: Python's `_slug()` and Postgres's `lower()`
    diverge on some non-ASCII input (Turkish dotted capital `İ` lowercases
    to two codepoints in Python, one in Postgres), so the authoritative
    value is written once in Python on every `upsert_noun()` call, with a
    best-effort SQL backfill for rows that predate the migration.
- **`scripts/migrate.py` sorted migrations lexicographically, not numerically** -- "V10" sorted before "V2" as strings, so every double-digit migration ran before every single-digit one. Latent since V10 landed; didn't affect `v1.0.0` because no migration before V24 happened to depend on a table a single-digit migration created in a separate file, so either order produced the same end state. Exposed by V24 (`ALTER TABLE noun ...`), which depends on V9 (`CREATE TABLE noun ...`): CI caught it as `relation "noun" does not exist` on a fresh database. Fixed to sort by the numeric version. No hotfix needed for `v1.0.0`; already-installed databases have V1-V23 recorded and only run V24 under the corrected order.

## [1.0.0] - 2026-11-27

First public release. Covers everything on `main` since tag `v0.9.0`, including what
tag `v0.10.0` (`e55ac82`) pins. `v0.10.0` was a pin for the LongMemEval dry run, not a
release, and it has no changelog section of its own.

### Added
- **Tiered memory injection and agent fetch tools (Spec 8, #117).** The injected memory block
  now holds a capped number of full spans (`full_span_cap`, default 4) plus short pointer
  summaries (`pointer_cap` 15, `pointer_token_budget` 300). The agent gets two provider-scoped
  tools: `memory_get` (fetch full bodies by id) and `memory_search` (search memory directly).
  Per-turn limits: `memory_get_max_ids` 10, `memory_search_max_k` 10,
  `memory_tool_calls_per_turn` 5.
- **Graph layer: claims, extraction, shadow retrieval (#91).**
  - Owner-scoped claims built from evidence rows, with event-time timelines (V18).
  - A `durable_job` queue (V19), with rules and model extraction running on a worker off the
    prompt path.
  - A `retrieval_shadow` log (V20/V21) that compares RRF/MMR claim retrieval with a bounded
    2-hop walk against the served path, without changing the prompt.
- **Opt-in hybrid claim retrieval (#94):** `retrieval_mode: hybrid` serves grounded facts with
  cited supporting turns. The default stays `vector`.
- **Opt-in model claim extraction with batching and usage tracking (`f2a02a5`).**
  `extract_mode: rules_then_model` batches eligible user turns (8 turns, 10-minute idle,
  30 minutes from the first turn, or session close). `/api/health` reports pending jobs,
  model calls and token usage. The default stays `rules_only`.
- **Spec 3 model tier (#103, #105, #106):**
  - First-person grounding.
  - Same-session context loading.
  - `extract_model_schema` (`json_object` | `json_schema`).
  - Wider paraphrase cues and role normalization.
  - Content-free turns no longer enqueue model jobs.
- **Spec 4: assistant replies as unconfirmed claims (#108),** behind
  `extract_assistant_replies` (default `false`). Assistant-only facts stay `unconfirmed` and
  never become current on their own. Injected `<memory>` blocks are stripped before extraction.
- **Spec 5: work memory, EXPERIMENTAL (#109, #110):**
  - `work_item` / `work_artifact` / `work_event` tables (V23), behind `work_capture`
    (default `false`).
  - Keyed HMAC content hashes.
  - Fixed false positives in the verdict matcher, and synthetic rows are no longer picked as
    the "ask".
  - Nothing populates `work_artifact` yet (T5.5b). Gate G5, which decides whether this turns
    on by default, has not passed.
- **Spec 7: session-level task splitting for work capture (#115).** Uses rule-based boundaries
  with no model call. Each closed segment gets its own `extract_work` job. Marker-only
  segments merge into a neighbor, and status lookahead is added. Gate G7 decides whether
  production item extraction runs.
- **Claims Graph Explorer (#93):** a live storage inspector at
  `http://127.0.0.1:7890/api/librarian/explorer`, owner-scoped and read-only, with an optional
  Hermes Desktop sidebar pin (`desktop-plugins/graph-explorer/`).
- **Spec 0 golden-extraction eval harness (#95), plus Spec 1 paste segmentation with a
  `document` speaker and Spec 2 first-person functional rules (#96):**
  - First-person rules: `lives_in` / `based_in` / `works_for` / `role_is`.
  - Migration V22.
  - Golden-set precision went from 0.556 to 0.909 and recall from 0.455 to 0.909. Sources:
    `docs/evals/2026-11-17-golden-rules-only.json` (before) and
    `docs/evals/2026-11-17-spec1-2-merged-golden-rules-only.json` (after).
- Entities with alias equations and merges; a span deletion API that rebuilds what the spans
  supported.
- Health and verify report claims by status, job counts, drift repair, and the legacy
  migration check.
- Retrieval eval harness for the provider (`scripts/eval_memory.py`, #90).
- Durable write outbox (V16 `write_outbox`, V17 idempotency):
  - `sync_turn` / `on_memory_write` record each write before queuing it.
  - When the queue is full, the write is deferred to the outbox instead of dropped.
  - Leftover rows replay at start and every 30 s with `SKIP LOCKED` claims.
  - Replays carry `outbox_id`, so a turn is not written twice. (See Known issues: #119.)
- Harness metrics: entity coverage, cross-owner leakage, and a burst/shutdown/replay
  durability mode (`--durability N`).
- The resolved Postgres target is logged at startup with the password stripped (`redacted_dsn()`,
  #111).

### Changed
- **`tiered_injection` now defaults to `true`** (Spec 8, Gate G8 passed on T8.4c,
  `docs/evals/t84c_final_report.json`).
  - Both independent graders' 95% CIs on the paired multi-span accuracy delta exclude zero.
  - Win/loss favors "on" 11-1 and 13-0.
  - The 5 single-fact controls show zero regression.
  - The two earlier rounds are in the same file trail: T8.4 was null
    (`docs/evals/t84_final_graded_report.json`) and T8.4b was small
    (`docs/evals/t84b_final_graded_report.json`).
  - To get the old unlimited-full-span behavior back, set `tiered_injection: false` in a
    profile's config.
- `memory_get` / `memory_search` ids are source-qualified (#117 review):
  - A bare number is a conversation, `mem:<id>` is a memory entry, and `doc:<id>` is a doc
    chunk. `memory_get` fetches each one from its own owner-scoped table.
  - `memory_get` returns full bodies (redact the whole body, then window, then escape). When the
    output budget binds, it reports `truncated` with `next_offset` and lists `omitted` ids.
  - `memory_search` applies the real conversation role and the same uptake/claim overlays as
    prefetch.
- **Ingest embeds mentions in batches (#122).** A turn's mention labels go through one
  `embed_texts()` call instead of one `embed_text()` call per mention. On the 3 profiled
  LongMemEval questions this meant about 4.6× fewer embed calls and 1.3–1.8× less time in the
  embedding stage (`docs/evals/longmemeval/batching_fix_before_after.json`).
  - Total wall-clock per question did not improve in that measurement (average 0.95×). The
    eval database grew between passes, and the unscoped noun-label scan (#123) got slower as it
    grew.
  - Vectors match per-call embedding within 1e-4.
- **The local embedder is shared process-wide (#122).** In-process fastembed/ONNX embedders are
  cached by model, so creating several providers in one process no longer loads several copies
  of the model. HTTP-backed embedders are deliberately not shared, because they are bound to
  the event loop that created them.
- **Retrieval packing (#114):**
  - Similarity is now the primary sort key within a bin.
  - 30% of the token budget is reserved for the strongest matches across both bins.
  - The default `min_similarity` floor went from 0.55 to 0.58.
- Embeddings default to in-process fastembed/ONNX (`nomic-embed-text`, 768-d), and Ollama is
  no longer a prerequisite. `hermes-memory-install` warms the local model. Set
  `HYBRID_AGE_EMBED_URL` only if you want an HTTP override. When upgrading an install, remove
  any leftover `HYBRID_AGE_EMBED_URL=…11434…` from `.env` to switch off Ollama.
- Claims are owner-scoped and derived from evidence (`claim_evidence`).
  - `status` replaces `valid`, which is now a read-only mirror.
  - Contradictory statements resolve to the newer one.
  - Functional facts (lives in, works for, based in, …) keep an event-time history, and
    corrections restore the previous value.
- Rules extraction is stricter: `RULES_VERSION` 4, proper names must be mixed-case, and Title-Case
  `is` needs a proper-name subject. Markdown/code junk objects are rejected, and shell pastes
  count as code (#99, #100, #101).
- Write capture uses the `durable_job` table, and `write_outbox` is no longer written.
- Graph expansion is owner-scoped. A path is kept only if one of its provenance turns belongs
  to this memory owner, and its provenance is trimmed to those turns.
- `hermes-memory-verify --dsn` uses that DSN for the provider write path too.
- Local integration smoke tests honor pytest's explicit `--dsn` and reject targets outside the
  isolated `hermes_test` database.
- Extraction jobs convert captured ISO timestamps to timezone-aware datetimes before binding
  them to `timestamptz`.

### Security
- **Redaction hardening (#117).** While grading the T8.4 eval, two real secrets were found
  passing through the full-span render path: a password written in prose and a phone number.
  `_span_tag` (the Tier-1 / `memory_get` path) now redacts before escaping. New rules cover
  prose passwords, phone numbers and email addresses, and the JWT-shape and prose-password
  patterns were tightened against false positives. The leaked copies were scrubbed. Details:
  `docs/hermes-memory-dev-spec.md` `8.5.1.
- Work-item summaries redact credentials before summarizing (#115).
- The legacy injection renderer now escapes stored content, so a span containing
  `</PAST_CONTEXT>` or a fake `<system>` block can no longer close the memory fence (#114).

### Known issues
- [#118](https://github.com/rubyrayjuntos/hermes-memory/issues/118): content containing `$`
  fails to get a graph vertex. The failure is logged as a warning and not fatal; the
  conversation row still lands. Reproduced with a test (`xfail(strict=True)`, PR #120).
- [#119](https://github.com/rubyrayjuntos/hermes-memory/issues/119): under heavy write pressure,
  when the outbox fallback also times out, `sync_turn()` can drop a write with only a WARNING
  log line. Reproduced with a test (`xfail(strict=True)`, PR #121).
- [#123](https://github.com/rubyrayjuntos/hermes-memory/issues/123): every turn write reads the
  whole `noun` table, so ingest slows as the database grows.
- [#125](https://github.com/rubyrayjuntos/hermes-memory/issues/125): `test_two_sessions_share_nouns_without_passport_bleed`
  (property test, hypothesis-driven) fails on a clean `main` checkout -- confirmed pre-existing,
  not a regression from any merged PR. The `observed_boosts == {0.0, 1.0}` assertion is too
  strict for some small hypothesis-shrunk examples (few labels/turns can legitimately produce
  zero 2-hop provenance-boosted edges). Marked `xfail` (not `strict`, since hypothesis-driven
  generation could legitimately XPASS by chance on some runs), PR #126.

## [0.9.0] - 2026-11-14

Pre-release for human-observed install testing. Not a public release.

### Added
- Install without a clone: the wheel bundles the install assets and records the commit it was built from. `pip install git+https://github.com/rubyrayjuntos/hermes-memory@<tag-or-commit>`, then `hermes-memory-install`.
- Plugin manifest (`plugin.yaml`) declares dependencies; `hermes memory setup hybrid-age` admits them into Hermes's runtime.
- `hybrid_age.memory_scope` (default `shared`): one memory per profile across chat sessions; `session` restores per-chat isolation.
- Disposable release gate (`scripts/release_gate.py`) and an isolated live lifecycle (`--execute`).
- Fountain live inspector (`docs/graph/fountain.html`) via `hermes-memory-api` on `127.0.0.1:7890`.
- First-time install CLI (`hermes-memory-install`) plus upgrade / migrate / uninstall / backfill.
- Instrumented prefetch / injection cockpit and graph path expansion (#59).
- Write-outcome ledger (`WriteOutcome` / `WriteLedger`): drain records enqueue, embed, SQL turn, flower, nouns, mentions, and memory SQL; counts `dropped_writes`, `writes_failed`, `embed_null`, `graph_degraded`. Counters are process-local (restart zeros them); `record()` redacts `detail`. After insert B, `conversations.drain_status` is `complete` / `embed_null` / `graph_degraded` (V11). L1 insert failure still leaves no row. Live-shaped eval counts unpassported turns via the passport anti-join, not `drain_status`.

### Security
- Viz API CORS scoped to loopback/`null`; bind remains `127.0.0.1` (#61).
- Ingest transaction SAVEPOINT / batched MERGE hygiene (#62).
- Secrets/config hygiene: password leak fix, atomic config, `sql/example` (#63).
- Ghost kNN DoS caps and namespaced bridge keys (#60).

### Changed
- Documented clone-first wheel and provider discovery, recorded installation ownership, and safe uninstall behavior.
- CI is pip-only (no Poetry). Lint job runs ruff + mypy on extracted modules.
- Nightly job runs a real Ollama embed e2e (`hermes-memory-verify`), not a stub.
- Integration CI runs `test_verify_pipeline` and `test_bridge_symmetry` against `HYBRID_AGE_DSN`.
- P3/P4 property tests are live on `extract_nouns` (docs no longer claim they are skipped).
- Legacy Title-Case cosine linker lives in `about_concepts.py`; conversation writes use mentions + flower.
- Ingest boots like the provider: `apply_pending_migrations` then `Store.require_schema_head`.
- Viz API split: `graph_runtime` / `graph_http` / `graph_server` entrypoints.
- Librarian/pane health merges write-ledger counters into the Store health payload.
- Conversation drain stamps `drain_status` after insert B (`complete` / `embed_null` / `graph_degraded`). Live-shaped eval still uses the passport anti-join for `unpassported_count`, not this column. Prefetch still returns `""` for both empty recall and read failure; logs distinguish them (`prefetch empty recall` vs `prefetch failed`).
- Rewrote ABOUT recency integration as mentions + magnitude ranking (`test_expand_graph_stronger_mentions_ranks_first`); mentions decay stays in `store_expand` / walk tests.

### Fixed
- Uninstall: compose shutdown needs the interpolation variable; no longer calls a nonexistent `hermes restart`; `--keep-db` keeps the password its volume needs.
- Verify cleanup removes claim rows before synthetic conversations (RESTRICT foreign keys).
- Provider loads in the gateway (dependency admission) and no longer logs failed imports for CLI modules.
- Shared memory is owned per profile, so profiles on one database do not merge memories.
- Source distributions and checkout installs keep the pinned commit and dirty state.
- Prefetch fencing so Hermes sanitize keeps SEED/Path (#58).
- Graph search packing, live graph name, concept embed batching (#59 review).

## [0.1.0] - 2026-08-24

First tagged release. Six kanban cards ([docs/plans/board.md](docs/plans/board.md)).

### Added
- **C1 — Scaffold & consolidation:** `src/hermes_memory/` package layout with
  `register(ctx)` entry point; dashboard HTML moved to `docs/dashboard/`;
  extraction prototypes parked under `legacy/scripts/`; dev extras.
- **C2 — Docker + schema + indexes:** thin Dockerfile over
  `apache/age:release_PG17_1.6.0` + pgvector (PG17 1.7.0 tag does not exist);
  docker compose stack on `127.0.0.1:5450` with healthcheck; `sql/init/*.sql`
  creating extensions, tables (extractor-ready columns), HNSW/GIN/BTREE indexes,
  and the `hermes_knowledge` graph on first boot.
- **C3 — Provider port:** `HybridAgeMemoryProvider` implementing the Hermes
  `MemoryProvider` ABC (`provider.py`, `config.py`, `embed.py`, `store.py`);
  config_schema powering `hermes memory setup hybrid-age`; installable via
  plugin dir or pip entry point `hermes_agent.memory_providers`.
- **C4 — Ingest port:** `hermes-memory-ingest` CLI — hash → chunk → embed →
  pgvector + batched AGE MERGEs + bridge rows; dedup (re-run = 0 new entities)
  and file-hash drift detection with per-codebase state files.
- **C5 — Verify harness & tests:** `hermes-memory-verify` end-to-end smoke-check
  CLI; Hypothesis property suite P1–P8 (18 passed / 1 skipped; P3/P4 deferred to
  v0.2); GitHub Actions CI — unit matrix, integration job, nightly stub.
- **C6 — Docs truth-pass:** README rewritten against reality, CONTRIBUTING
  updated (kanban flow, test requirements, DDL rules), architecture.md refreshed,
  AGE quirks extended, this changelog created.

### Notes
- Tested against Hermes Agent v0.20.x. MIT licensed.

## Document changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 1.1 | 2026-08-24 | 2026-11-13 | Codex | Record packaging and lifecycle contract documentation. |
| 1.2 | 2026-08-24 | 2026-11-14 | Claude | Put `[Unreleased]` above `[0.9.0]`; moved items already in tag `v0.9.0` into the 0.9.0 section; added eval harness and Phase 0 entries. |
| 1.3 | 2026-08-24 | 2026-11-14 | Codex | Record isolated explicit-DSN support for the integration smoke suite. |
