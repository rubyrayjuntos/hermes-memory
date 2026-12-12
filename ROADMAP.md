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

For the accessibility metrics in [docs/evals/accessibility-and-efficiency.md](docs/evals/accessibility-and-efficiency.md), a missing number is **not measured yet**. That phrase does not replace `not run` or `unknown` on the older rows.

## Horizons

Three horizons sit on top of the sprints. They do not move a date, drop an item, or change a must-be-green cell in the date table.

**I — The product.** A useful core one person can install and trust. Sprint 0, the visualizer page (item V), and the core accuracy track through v1.6.0 (items 3 and 5–8). Optional modules stay off. The principles are [PRINCIPLES.md](PRINCIPLES.md).

**II — The platform.** The contract other people build on, without editing the core: the module manifest, the extension interface, one small reference module, the eval harness, and contributor docs. That is Sprint 1 (items 1, 2, and 4). The reference module is item 1's fixture, documented so someone can copy it. Contributor onboarding is item 4, not a note that waits until after the sprint. The field list is [the manifest contract](docs/superpowers/specs/2026-12-04-module-manifest-contract.md). The harness records the accessibility metrics, which are not measured yet.

**III — The ecosystem.** Modules and maintainers who are not this repository. No sprint and no date. It starts only after the readiness rule. Items 9–12 stay this repository's optional track. They are not handed to outside maintainers by this section.

## Readiness

Before this project actively recruits contributors, all three of these exist:

1. A useful core (Horizon I). The v1.0.2 install path is the minimum a new person can run.
2. A stable documented module contract. The contract document is the spec above. Stable means the Sprint 1 loader reads it, not only that the spec is merged.
3. A reproducible eval (item 2's harness). A plan is not a run.

Writing [PRINCIPLES.md](PRINCIPLES.md), the contract, or this file is not recruiting. Issues and GitHub Discussions stay open. Asking people to build modules waits until the three lines above are true.

## Success milestones

**Goals, not forecasts.** Nothing in this list is a date or a promise. The sprint table is the calendar. These are how we will know the platform worked.

- **Headline.** The first module built outside this repository installs, migrates, disables, and removes through the manifest, with no change to core code.
- A new contributor follows CONTRIBUTING and the manifest contract and opens a pull request that only adds a module.
- The zero-extra-LLM-calls baseline, and one optional module, each have a cited file on the reference hardware. A machine that was not run is **not measured yet** in that file.
- The installer and the visualizer show resource and data-exposure text taken from the module manifest, not from a hardcoded claim.

## Release train

- `main` is always releasable. A red required check blocks merge.
- **The date is fixed and the scope moves.** Each sprint tags on its target date. An item that is not green rides the next release behind its flag (default off). The tag is not slipped to finish it. Must-be-green lists are in the date table.
- New modules merge behind a flag that defaults off. Item 1 (the manifest) is what makes that the normal path instead of a one-off config key. The installer and the visualizer read resource and data-exposure lines from that manifest. They do not hardcode those claims. Until the readers land, those lines are not shown.
- A module's default flips to on only after its benchmark delta is in a file and no named category regresses. The flip is its own commit, cited in the release notes.
- Rollback is the flag back to off, plus the previous tag. The manifest records the flag. Uninstall/reinstall of a tag is the operator path `scripts/release_gate.py` already describes. A database migration that is not a flag stays additive so the previous tag still boots.

## Where the track starts

The LongMemEval-S 500 run on v1.0.1 is still unfinished. Finished accuracy is `not run`. On 2026-12-04 Ray moved the re-run into Sprint 1 as its first item. The plan is in [Sprint 1 work order](#sprint-1-work-order).

Figures marked **MEM-8** are from Ray's read-only pass on 2026-12-02 over the shared 181 answered questions of that in-progress run (0 temporal, 0 knowledge-update, and 0 assistant questions in those 181). They are not a file in this repository and they are not a finished 500 score.

MEM-8, as Ray stated it: 49 multi-session misses in the tiered-off/on union; retrieval incomplete for 67–80% of misses; about 92% of the multi-session misses are counting, sum, or duration; 0 of 230 multi-session evidence turns have claims.

## Dates

These dates are a calendar on the assumptions below. They are not a measurement. Ray can change an assumption and the dates move with it.

- The LongMemEval-S 500 wrap-up (re-runs of the gated questions, full-context 50, judging, the report) finishes before Sprint 0. Ingest ETA was about Friday 4 December 2026. That wrap-up is **not** inside the sprint lengths. Finished accuracy is `not run`. If the report is not in the repo on the morning of Monday 7 December 2026, Sprint 0 starts the next working day after it lands, and every later date shifts by the same number of working days.
- Sprint 0 starts Monday 7 December 2026 under that assumption.
- This is AI-agent coding. Time goes into a short implementation spec first, then the build. **Per item: 1 spec day + 2 build days**, the top of "about 0.5–1 day of spec plus 1–2 days of build". One item is one PR, on its own agent.
- **Independent items in a sprint run in parallel.** The sprint's agent window is the longest lane, which is 3 working days when every lane is one item. Serialize only a real dependency. Those are listed under each sprint. Sprint 0's six items have none between them.
- What agents do not speed up: Ray's review, CI, and benchmark wall-clock. **Ray reviews up to 3 PRs per working day**, starting the next working day after the agent window. Review days for a sprint are `ceil(PR count / 3)`. One PR still takes one review day. CI for lint, property, and integration is hours and fits in that review day. An answer-only re-run on the already-ingested eval database is fast and cheap and fits in the 2 build days. A fresh ingest does not. Ingest is DB-write bound. No sprint budget below includes a fresh ingest. The ~600 s/question figure still has no source file.
- Plus **1 release-buffer day** after review.
- A parallel sprint with N items is `3 + ceil(N / 3) + 1` working days. Sprint 0 is 6 items: 3 + 2 + 1 = 6 working days, Mon 7 Dec through Mon 14 Dec, tag **Tue 15 Dec 2026**.
- Skip Saturday, Sunday, 24 December 2026, 25 December 2026, 31 December 2026, and 1 January 2027.
- Sprints still run one after another, because each release is the base for the next. Items inside a sprint do not wait on each other unless a dependency says so.
- Required checks on `main` are Ray's GitHub setting and are not in the agent days.

**The date is fixed and the scope moves.** A sprint tags on its target date. Any item that is not green rides the next release, behind its flag, default off. The tag is not held for it.

| Sprint | Version | Start | Target | Lanes (parallel) | Must be green to tag |
|---|---|---|---|---|---|
| 0 | v1.0.2 patch | Mon 7 Dec 2026 | Tue 15 Dec 2026 | Six, no dependencies between them: installer; free CI; #118 and #127; docs pass; visualizer fix-or-flag; prefetch warm-up | Install and uninstall from the wheel in a clean venv. CI lint, property, and integration green. Tag matches `pyproject.toml` and `CHANGELOG.md`. Fresh AGE+pgvector database migrates from zero. Upgrade from the v1.0.1 tag and rollback to it, via `scripts/release_gate.py` in Actions. The visualizer page either loads or is behind a flag marked experimental. After a cold init, the first prefetch that should hit stored context returns it within `prefetch_timeout_s` (default 2), and a timeout is logged or marked rather than silently treated as no memory. Defaults for `retrieval_mode`, `extract_mode`, and `tiered_injection` match v1.0.1. |
| 1 | v1.1.0 minor | Wed 16 Dec 2026 | Tue 22 Dec 2026 | Three, independent: manifest and the reference module; harness (uses today's config fields); owner-isolation, CONTRIBUTING, and onboarding | CI green. Manifest installs one fixture module and rolls it back with conversations unchanged. Owner-isolation test green. Harness refuses port 5450 and 5452. |
| 2 | v1.2.0 minor | Wed 23 Dec 2026 | Mon 4 Jan 2027 | One. Depends on the manifest and on Sprint 0's page decision. | CI green. Visualizer shows which manifest modules are on, or the page stays behind the Sprint 0 experimental flag and this tag does not claim it. |
| 3 | v1.2.1 patch | Tue 5 Jan 2027 | Mon 11 Jan 2027 | One. Depends on the harness. Answer-only on the reused eval DB. | CI green. Defaults from v1.1.0 unchanged. Baseline sweep JSON under `docs/evals/`. |
| 4 | v1.3.0 minor | Tue 12 Jan 2027 | Mon 18 Jan 2027 | One. Depends on the manifest and the harness. | CI green. Quantity flag off unless a cited JSON shows no category regression. Two-$15 no-collapse test green. |
| 5 | v1.4.0 minor | Tue 19 Jan 2027 | Mon 25 Jan 2027 | One. Depends on the manifest and the harness. | CI green. `lexical_arm` default false. Owner-scoped lexical test green if the flag ships; otherwise it rides forward. |
| 6 | v1.5.0 minor | Tue 26 Jan 2027 | Mon 1 Feb 2027 | One. Depends on quantity rows. | CI green. Lookup accuracy does not drop vs the unrouted baseline. Router flag off if that file is missing. |
| 7 | v1.6.0 minor | Tue 2 Feb 2027 | Mon 8 Feb 2027 | One. Depends on the harness and the fixed sweeps. | CI green. `vector_k` still 12 and the injection cap still 1080. |
| 8 optional | v1.7.0 minor | Tue 9 Feb 2027 | Mon 15 Feb 2027 | One. Depends on sweeps, quantities, routing, and adaptive k. | Skip the tag if the item is still Maybe. If tagged: CI green, and the pass is not on the default prefetch. |
| 9 optional | v1.8.0 minor | Tue 16 Feb 2027 | Mon 22 Feb 2027 | One. Depends only on the manifest. | CI green. `doc_tools` default off. Fixture test green, or the module rides forward. |
| 10 optional | v1.9.0 then patches | Tue 23 Feb 2027 | Mon 1 Mar 2027 | Six, parallel. Depends on quantities and on the keyword router, not on each other. Curator does not wait on the other five models. | Each patch tags only with its own `docs/evals/` JSON. No JSON, no claim. GPU numbers stay `not run` if the T1000 has not been run. |
| 11 optional | v1.10.0 | Tue 2 Mar 2027 | Wed 10 Mar 2027 | Four, parallel: throughput, poisoning, retention, re-embed. 10M is not in this tag. | CI green. Owner-isolation still green. Poisoning test green, or that guard rides forward. |
| 11 optional | v1.10.1 | Thu 11 Mar 2027 | Wed 17 Mar 2027 | One, after v1.10.0. Harness only. | The 10M report exists, or this tag is not cut. The date is the harness, not a finished ingest. |

Optional sprints are 8, 9, 10, and 11. Skipping one starts the next sprint the following working day, earlier by that sprint's working days (5, 5, 25, and 22).

| If you skip | Core track through v1.6.0 | Last optional target |
|---|---|---|
| Nothing | Mon 8 Feb 2027 | v1.10.1 on Wed 17 Mar 2027 |
| Sprint 8 only | unchanged | later sprints start 5 working days earlier |
| Sprints 8 and 9 | unchanged | earlier by 10 working days |
| Sprints 8–10 | unchanged | Sprint 11 starts Tue 9 Feb 2027 |
| Sprints 8–11 | Mon 8 Feb 2027, and the train stops | — |

## Sprint table

| Sprint | Release | Items | What users get | Release exit |
|---|---|---|---|---|
| 0 | **v1.0.2** patch, tagged 2026-12-04 (`42a5f48`) | Six parallel lanes: installer, free CI, #118 and #127, docs, visualizer fix-or-flag, prefetch warm-up | A plugin you can install from a wheel and roll back to v1.0.1. The visualizer page is not broken. The first prefetch after a cold start is not an empty memory. | Done. Tag `v1.0.2`. |
| 1 | **v1.1.0** minor, tagged 2026-12-04 (target was Tue 22 Dec 2026). **Done**, except the LongMemEval re-run, which is **not run** | Work order: LongMemEval re-run, then the release process, then the three lanes (manifest and the reference module; harness; isolation and contributor onboarding) | Same default memory behavior. A manifest, a copyable reference module, and onboarding pages if they are green. The re-run's numbers stay **not measured yet** until its files exist. | Must-be-green list. See [Sprint 1 work order](#sprint-1-work-order). |
| 2 | **v1.2.0** minor, target Mon 4 Jan 2027. **Merged** (#147, 2026-12-04). `v1.2.0` was not tagged; Sprint 2 ships together with Sprint 3 in **v1.2.1** | One lane. Depends on the manifest and the Sprint 0 page decision. | A page that shows which modules are on and the rows they wrote. | Must-be-green list. |
| 3 | **v1.2.1** patch, target Mon 11 Jan 2027. Baseline and the `vector_k_48` / `hybrid` sweeps finished 2026-12-08 (#157). Sprint 3 ships together with Sprint 2 in **v1.2.1**; the tag follows this release prep | One lane. Depends on the harness. | No default change. A published sweep JSON for every arm that finished. | Must-be-green list. |
| 4 | **v1.3.0** minor, target Mon 18 Jan 2027 | One lane. Depends on the manifest and the harness. | Opt-in counting and sums if the flag is in the tag. | Must-be-green list. |
| 5 | **v1.4.0** minor, target Mon 25 Jan 2027 | One lane. Depends on the manifest and the harness. | Opt-in lexical retrieval. Default off. | Must-be-green list. |
| 6 | **v1.5.0** minor, target Mon 1 Feb 2027 | One lane. Depends on quantity rows. | Lookup stays on today's path when the router ships. | Must-be-green list. |
| 7 | **v1.6.0** minor, target Mon 8 Feb 2027 | One lane. Depends on the harness and the sweeps. | An opt-in stop rule if the JSON exists. k=12 and the cap stay the default. | Must-be-green list. |
| 8 optional | **v1.7.0** minor, target Mon 15 Feb 2027 | One lane. Depends on sweeps, quantities, routing, and adaptive k. | Nothing, unless the residue says to build it. | Skip the tag if the item is still Maybe. |
| 9 optional | **v1.8.0** minor, target Mon 22 Feb 2027 | One lane. Depends only on the manifest. | Opt-in doc tools. Default off. | Must-be-green list. |
| 10 optional | **v1.9.0** then patches, target Mon 1 Mar 2027 | Six parallel lanes. Curator does not wait on the other models. | One opt-in local model at a time, each only with its JSON. | Must-be-green list. |
| 11 optional | **v1.10.0** Wed 10 Mar 2027, **v1.10.1** Wed 17 Mar 2027 | Four parallel lanes, then the 10M harness alone. | Safer deletes and a documented ingest profile. Not a 10M claim until v1.10.1, and that date does not include the ingest. | v1.10.0 must-be-green list. v1.10.1 only if the report exists. |

## Summary

| # | Item | Sprint | Core / optional | LOE (estimate) | ROI | Verdict |
|---|---|---|---|---|---|---|
| 0a | Branded install/uninstall CLI | 0 | Core | 1 spec day + 2 build days | The front door. A clean venv, each option explained. | Yes |
| 0b | Free CI release jobs | 0 | Core | 1 spec day + 2 build days | A tag that installs, migrates, and rolls back. | Yes |
| 0c | Land #118 and #127 nits | 0 | Core | 1 spec day + 2 build days | Turns with `$` can get a Turn vertex. Nits are unread. | Yes |
| 0d | Docs pass | 0 | Core | 1 spec day + 2 build days | README matches v1.0.2. | Yes |
| 0e | Visualizer page: fix or experimental flag | 0 | Core | 1 spec day + 2 build days, parallel with the other Sprint 0 lanes | A release cannot ship a page that errors. | Yes |
| 0f | Cold-start prefetch warm-up | 0 | Core | 1 spec day + 2 build days, parallel with the other Sprint 0 lanes | First question after launch is not an empty memory. Evidence is Ray's 1 Dec 2026 traces, not in the repo. | Yes |
| 1 | Module manifest and the reference module | 1 | Core | 1 spec day + 2 build days | Later modules stay flag-off. The fixture is the module a contributor copies. No benchmark delta by itself. | Yes |
| V | Full data visualizer | 2 | Core | 1 spec day + 2 build days | Shows which modules are on and the rows they wrote. Not a MEM-8 accuracy move. | Yes |
| 2 | Eval harness + landing gate | 1 | Core | 1 spec day + 2 build days | Makes every later exit number real. Includes the `_eval\b` fix. | Yes |
| 3 | Fixed sweeps (k, cap, tiered, hybrid) | 3 | Core | 1 spec day + 2 build days, plus answer-model spend (`unknown` $) | Tests k=12 and the ~1080-token cap. Answer-only, so the runtime fits. | Yes |
| 4 | Owner-isolation test + contributor onboarding | 1 | Core | 1 spec day + 2 build days | Required before other people extend the plugin. Onboarding pages, not a recruiting drive. | Yes |
| 5 | Typed quantities + SQL aggregate | 4 | Core | 1 spec day + 2 build days | MEM-8 counting/sum/duration misses. 0/230 evidence turns have claims. | Yes |
| 6 | Lexical arm + recency RRF | 5 | Core | 1 spec day + 2 build days | The 67–80% retrieval-incomplete misses, for exact tokens. Flag stays off. | Yes |
| 7 | Question-type routing | 6 | Core | 1 spec day + 2 build days | Lookup questions skip the wide path. | Yes |
| 8 | Adaptive k | 7 | Core as a measurement | 1 spec day + 2 build days, plus answer-model spend (`unknown` $) | A stop rule. Defaults do not flip. Answer-only. | Yes |
| 9 | Cached query-time extraction (counting only) | 8 | Optional | 1 spec day + 2 build days | Only the counting residue left after 3, 5, and 8. | Maybe |
| 10 | Docs-as-memory | 9 | Optional | 1 spec day + 2 build days | Docs questions, not the 49 multi-session misses. | Maybe |
| 11 | Small models + background curator | 10 | Optional | 1 spec day + 2 build days per model; six of those if all ship | Residue after the rules. GPU timings are not agent days. | Maybe |
| 12 | Throughput, poisoning, retention; 10M last | 11 | Optional | 1 spec day + 2 build days per slice (four slices, then the 10M harness) | Scale and abuse resistance. The 10M ingest is not in the 2 build days. | Maybe |

## Items

### Sprint 0. A lightweight, release-ready plugin

**Core. Sprint 0. v1.0.2.** Status: Done. Released as tag `v1.0.2` on 2026-12-04. The annotated tag object is `4ef69f5`. It points at commit `42a5f48` (`release: bump version strings and changelog to 1.0.2`, #141). The GitHub Release is [v1.0.2](https://github.com/rubyrayjuntos/hermes-memory/releases/tag/v1.0.2). The `GitHub Release` job on that tag succeeded and attached `hermes_memory-1.0.2-py3-none-any.whl`.

**Goal.** A patch a new user can install from a wheel, uninstall, and roll back to v1.0.1, without a broken visualizer page, without a cold start that looks like amnesia, and without the known `$` Turn-vertex bug still open.

**Lanes.** Six agents, six PRs, no dependency between them. Ray reviews up to 3 a day, so review is two working days (Thu 10 Dec and Fri 11 Dec). Buffer Mon 14 Dec. Tag Tue 15 Dec 2026.

**Contents.**

- Install and uninstall CLI in an isolated, clean venv. This is the front door. It is the old backlog installer: branded, and each option is explained with its pros and cons. `SKILL.md` `external_dirs` wiring is part of this item.
- Free CI, moved here out of Sprint 1: clean-venv wheel install, migrations from zero on a fresh AGE+pgvector database, upgrade from the previous tag plus rollback, `scripts/release_gate.py` running in Actions, and the wheel attached to the GitHub Release. **Required checks on `main` are Ray's GitHub branch-protection setting.** They are not a code change. List them as an action for Ray next to the tag.
- #118 is merged in #133 (`8f7e95f`). The #127 review nits were not re-read for this roadmap. Do not invent them.
- Docs pass: README quickstart, an honest feature list, and the roadmap link (the link is already in the README; the quickstart and the feature list are the rest).
- Visualizer-page decision. The page errored because Hermes blocks `127.0.0.1` URL calls. Ship a minimal fix, or put the page behind a flag marked experimental. A release-ready app cannot ship a broken page. The full visualizer is item V, not this decision.
- Cold-start prefetch warm-up. On Ray's machine, workspace traces from 1 December 2026 (not a file in this repo) showed the first `tiered_off` prefetches after a cold start at about 2.0–3.3 s, against the default `prefetch_timeout_s` of 2 (`config.py`). Those returned empty (`injected_chars=0`) and the answer was generated anyway. The same questions about 12 minutes later injected context in 0.13–0.49 s. Product fix, spec only, do not implement it in this docs change: warm the embedder and the DB connection at provider init or on first use, and add a test that the first prefetch after init returns context within the timeout when the rows are already stored. A timed-out prefetch should be logged or marked, not silently treated as "no memory." The four empty injections in MEM-8 may be this race or the landing-gate race. Do not merge those two causes without a trace that distinguishes them.

**Must be green, in addition to the date-table line.** The warm-up test cites a log line or a status field for a forced timeout, and a passing first-prefetch-within-timeout case. The 2.0–3.3 s and 0.13–0.49 s figures stay attributed to Ray's 1 Dec 2026 traces until a test log in the repo replaces them.

**Spec.** None yet. The CI audit in this file is the brief for the jobs. `scripts/release_gate.py` is the local version of the upgrade/rollback loop.

**Depends on.** The wrap-up report existing. Not on the manifest.

**Exit.** The Sprint 0 must-be-green list, with the workflow file path and the test output cited. #118 is merged, not merely on its branch.

**LOE.** Six parallel items, each 1 spec day + 2 build days (estimate). Wall clock is one lane, not six: 3 agent days + 2 review days + 1 buffer day. Tag Tue 15 Dec 2026.

**ROI.** Someone can install v1.0.2, roll back to v1.0.1, and not have the first question after launch look like amnesia. The cold-start times are Ray's 1 Dec 2026 traces, not a repo file. No finished LongMemEval score changes in this patch.

**Verdict.** Yes.

**Ray's action, not an agent task.** The seven job names in the honesty log are the protected set, by his decision on 2026-12-04. Protecting `v*` tags against update or deletion is still a GitHub settings step. This file did not re-read that settings page.

## Sprint 1 work order

**Status at v1.1.0 (2026-12-04).** S2 (release process, #144), the manifest and reference module (#146), the harness (#145), and owner isolation with onboarding (#143) are merged. S1's re-run is **not run**: the harness and `RUNBOOK.md` are in the repo, and the run needs Ray's Quadro T1000 and about 20 hours of ingest. It rides the next tag, and no accuracy or resource figure exists until its committed files do.

**Update 2026-12-05: ingest done, mixed run.** The full 500-question C3 ingest on the T1000 finished:

- **Questions:** 500/500, `failed_count` 0 on all four shards.
- **Wall time:** `real=41889.71` s, about 11.6 h.
- **Speed:** 690.2 to 697.8 ms per landed turn per shard.
- **VRAM:** flat at 1107 MiB.

The run is **mixed pre/post V25**. The V25 indexes (#152) were built concurrently at about question 96 to 100. Per-turn cost had climbed to as much as 1,934 ms/turn before that, and was about 161 to 163 ms/turn after. The numbers, their source files on Ray's machine, and the open items are in [RUNBOOK](docs/evals/longmemeval/500_run/RUNBOOK.md#full-c3-run-2026-12-04-to-2026-12-05-measured-mixed-prepost-v25). Only summary numbers are committed; the profile JSONs are not.

The 2 h ingest target was **not demonstrated** by that mixed run.

**Update 2026-12-07: clean V25 ingest is the timing baseline.** A fresh eval database `hermes_memory_eval_lme500_v25` was migrated to V25, then a full 500-question C3 ingest ran with those indexes in place from the first question:

- **Questions:** 500/500, `failed_count` 0, shards exit 0.
- **Wall time:** `TIME_FULL_C3_V25 real=7402.552` s, about 2 h 3 m (started 2026-12-05 20:05:38 CST, finished 22:09:01 CST).
- **Speed:** 121.6 to 122.6 ms per landed turn per shard. `graph_flower` is 65.12 to 65.91 ms/turn, down from 632.9 to 640.4 on the mixed run.
- **VRAM:** 1107 MiB. Embed server `failed_texts` 0. Database size after ingest: 8,858 MB.

That wall time is about 5.7× shorter than the mixed run (`real=41889.71` s). Ray accepted the ~2 h 3 m result as the ingest timing baseline; timing work is settled for now. The numbers and source paths are in [RUNBOOK](docs/evals/longmemeval/500_run/RUNBOOK.md#clean-v25-full-c3-run-2026-12-05-ingest-baseline). Only summary numbers are committed; the profile JSONs stay on Ray's machine.

Answering, judging, and finished accuracy against this V25 ingest are **not run**. QA/accuracy is **not measured yet**.

<a id="sprint-1-work-order"></a>

Decided 2026-12-04, after v1.0.2. Target stays **v1.1.0 on Tue 22 Dec 2026**. This section does not move that date. A fresh ingest is outside the agent-day formula. A metric this sprint does not collect is **not measured yet**. Horizon II is this sprint: the manifest, one copyable reference module, the harness, and onboarding. The roadmap item numbers below stay the summary-table numbers. The work order in front of them is what changed.

### S1. LongMemEval re-run

**Goal.** Replace the in-progress v1.0.1 snapshot with one re-ingest and one judged run whose dates, artifacts, and resource notes are in the repo. Finished accuracy on the old snapshot stays `not run`.

**What exists.** `docs/evals/longmemeval/500_run/` (#137) stamps haystack dates in `lme_full_ingest.py` via `sync_turn(captured_at=)`. `config.json` pins v1.0.1 (`98cd4b5`) and database `hermes_memory_eval_longmemeval_500`. That README is an in-progress snapshot. `docs/evals/longmemeval/500_run/artifacts/` is gitignored. Those partial figures are not this item's result.

**Deliverables.**

- Re-ingest on a fresh `*_eval` database named `hermes_memory_eval_lme500_v102`. Keep `hermes_memory_eval_longmemeval_500` for comparison. Ports 5450 and 5452 stay untouched. No `--reuse-dsn` onto `hermes_memory` or `hermes_memory_installed`.
- Pin the run to tag `v1.0.2`.
- `min_similarity` is the code default, 0.58. A 0.55 arm can be labelled later. It is not this baseline.
- The landing gate counts embedded turns (`embedding IS NOT NULL`), because the answer path is vector-only.
- Commit judgments, per-question metrics, retrieval traces that carry turn ids plus hashes and summaries, the ingest checkpoint metadata, and resource logs. Those traces do not carry raw haystack text. Full-text traces stay local and gitignored. The committed set needs a narrow gitignore exception. No API key in the committed files.
- Run Ray's Quadro T1000 (4 GB), plus a CPU-only arm on the same host with CUDA hidden, labelled `CPU-only on T1000 host`. The 8–16 GB RAM machine stays **not measured yet** until one exists. Peak RAM, peak VRAM, and retrieval latency are recorded for the machines that run. A machine that does not run stays **not measured yet**.
- The first configuration is the zero-extra-LLM-call baseline in `docs/evals/accessibility-and-efficiency.md`: `retrieval_mode: vector`, `extract_mode: rules_only`, `HYBRID_AGE_EMBED_URL` unset, `HYBRID_AGE_EXTRACT_URL` and `HYBRID_AGE_EXTRACT_MODEL` unset, every optional module off. Embeddings and rules are not a general-purpose LLM. The Hermes chat model that writes the reply is outside the provider. The call count is whatever the committed file records. Until that file exists, the count is **not measured yet**.

**Acceptance.** The committed files are the source for overall accuracy, accuracy by category, session and turn recall, latency, and the resource rows. `full_context` stays on its fixed 50-question subset and is not extrapolated to 500. Every number cites its file.

**Depends on.** Tag `v1.0.2` and the #137 scripts. It does not wait on the new harness.

### S2. Release process in the repo

**Goal.** A contributor cannot publish a `v*` tag by skipping the checks that were done by hand for v1.0.2. This item is plan-only as of 2026-12-04. It does not wait on the ingest to finish, and it is green before the v1.1.0 tag.

**Deliverables.**

- `scripts/release_check.py`, with tests. It refuses to publish unless the version strings match the tag, `CHANGELOG.md` has `## [<version>]` and that section names the pull requests since the previous tag, the seven protected checks are green on that commit, and `tests/test_release_wording.py` passes. The `GitHub Release` job is the publisher and is not a prerequisite of itself. `nightly ollama e2e` is cron-only and is not a gate. Before a tag is created, an existing `v*` tag of that name is a failure. On the tag-triggered publish path the triggering tag already exists, so the script allows that one tag when it points at the commit being checked, and fails when it points anywhere else. The script never moves or force-updates a tag. Defaults checked for v1.0.2 stay in the script until a later release changes them on purpose: `retrieval_mode` `vector`, `extract_mode` `rules_only`, `tiered_injection` true, and `GRAPH_EXPLORER_EXPERIMENTAL` false. The schema rehearsal's `--previous-tag` stays `v1.0.1` until the v1.1.0 cut.
- A workflow on `v*` tags and on `workflow_dispatch`. The tag path runs the script before publish and does not upload a release when the script exits non-zero. `workflow_dispatch` runs the same checks and does not create a tag.
- A sprint-close release checklist issue template under `.github/ISSUE_TEMPLATE/`.
- `CODEOWNERS` entries for the release files: `CHANGELOG.md`, `pyproject.toml`, `scripts/release_check.py`, `scripts/release_gate.py`, `tests/test_release_wording.py`, the new test, and the new issue template. `/.github/workflows/` is already owned.
- Protected `v*` tags are Ray's settings step. The template has a checkbox for it. The workflow cannot turn that setting on.

**Acceptance.** A `workflow_dispatch` against a commit that fails any line above exits non-zero and publishes nothing. A matching dry run prints pass for each line. A tag push whose tag points at the checked commit can publish. A tag that points at a different commit fails and is left where it is. Tag protection is recorded with the settings URL once Ray has done it.

**Depends on.** None on the re-run. It has to be green before v1.1.0 is tagged.

### Then the existing Sprint 1 lanes

These stay the summary-table items. They follow S1 and S2 in the list. The harness can be written while ingest runs only for the fixture path. The real-run shape waits on S1's committed files.

| Order | Roadmap item | What it is | Depends on |
|---|---|---|---|
| 3 | 2 | Eval harness and landing gate. Accept `hermes_memory_eval_lme500_v102` and `hermes_memory_eval_longmemeval_500`. Refuse `hermes_memory`, port 5450, and port 5452. Landing gate is `embedding IS NOT NULL`. Baseline `min_similarity` is 0.58. A missing accessibility key is the string `not measured yet`. | S1 for the artifact shape. Today's config fields before the manifest loader exists. |
| 4 | 1 | Module manifest and the reference module. The field list is already `docs/superpowers/specs/2026-12-04-module-manifest-contract.md`. The loader does not read it yet. | The contract doc (#140). Not on a finished 500 score. |
| 5 | 4 | Owner isolation and contributor onboarding. The page points at `PRINCIPLES.md`, the manifest contract, and `docs/evals/accessibility-and-efficiency.md`. It does not recruit. | None for the isolation test. Update the flag name in the manifest PR if it changes. |

A lane that is not green on Tue 22 Dec 2026 rides the next tag behind its flag, default off. The date stays.

### 1. Modular scaffolding and load manifest

**Core. Sprint 1.** Status: Done in v1.1.0 (#146). Exit test `tests/test_module_manifest_acceptance.py` inserts 3 conversation rows on `manifest_module_eval` and asserts the count stays 3 after the flag is turned off and after `reference_note` is dropped (source: that test). Batched writes are not in this change.

**Goal.** Fixed slots: on write, at retrieval, on rank, in the background. Each module has a flag that defaults off, and brings its own tables, migration, tests, and benchmark delta. The installer reads and writes one manifest: modules on, versions, migrations applied, dependency checks, a doctor/drift command, and secrets named only by env var. The manifest records embedder model and version. The module interface takes batched writes. Derived tables carry source turn ids so deletes propagate.

The fixture module is the small reference module. It is a real deliverable in this sprint, not a later backlog item. It declares the contract fields, uses no external inference, and is the file a contributor copies. The installer reads `resources` and `data_exposure` from that file. A hardcoded claim about RAM, VRAM, or what leaves the machine is a failed review.

**Spec.** Field contract: [module manifest](docs/superpowers/specs/2026-12-04-module-manifest-contract.md). Implementation spec for the loader: none yet. This section is still the brief for the code.

**Depends on.** The finished LongMemEval 500 is the start gate for the track, not a code dependency.

**Exit.** On a throwaway `*_eval` database: install from the manifest, enable one fixture module, migrate, turn the flag off, and show the doctor reports drift when that module's table is dropped by hand. Conversation row count is unchanged across rollback (cited from the test output). No production DSN. The same fixture is the reference module, and its manifest includes the contract fields. A test shows the installer took `resources` and `data_exposure` from that manifest. The date-table must-be-green line is unchanged. A contract field that is not green rides the next tag. The date does not move.

**LOE.** 1 spec day + 2 build days (estimate). If the doctor and the batch interface do not fit, they ride to the next tag behind the flag. The date does not move.

**ROI.** Items 5–11 can land dark. No MEM-8 category moves until a later module is enabled.

**Verdict.** Yes.

### V. Full data visualizer

**Core. Sprint 2.** Status: Merged (#147, 2026-12-04). Tag `v1.2.0` not cut; Sprint 2 ships together with Sprint 3 in `v1.2.1`. The page reads the Sprint 1 manifest (`source: "manifest"`). Exit tests: `tests/test_module_view.py` and the `*_eval` integration test `tests/test_module_view_rows.py`. This is the page. Sprint 0 only decides whether the current page is fixed or marked experimental.

**Goal.** Read the manifest and show which modules are on, then the rows those modules wrote. No model call. Do not fetch `127.0.0.1` from inside Hermes if that is what Hermes blocks. Sprint 0 picks the transport. This item fills one page: module on/off, and a count of rows. The page also shows that module's `resources` and `data_exposure` text from the manifest. It does not hardcode them. Later modules add a panel when they land. A new 3D explorer is out of this item.

**Spec.** [Sprint 2 modules visualizer](docs/superpowers/specs/2026-12-04-sprint2-modules-visualizer-design.md). `GET /api/librarian/modules` reads `modules/*/manifest.yaml` through `hermes_memory.module_manifest.load_manifest` and counts rows in each enabled module's own table. The Graph Explorer Modules tab renders a panel only for enabled modules. The docs-as-memory spec is a later graph, not this page.

**Depends on.** Item 1, and Sprint 0's page decision.

**Exit.** A fixture manifest with one module on and one off shows that split, and a row count for the module that is on. The resource and data-exposure lines on the page match the manifest, including a value of `not measured yet`. Turning the flag off drops the panel and does not delete conversations. No production DSN.

**LOE.** 1 spec day + 2 build days (estimate).

**ROI.** Users can see the memory and which optional modules they turned on. Not one of the 49 MEM-8 multi-session misses.

**Verdict.** Yes. Two build days cover that one page. Extra views ride to a later patch. The Mon 4 Jan 2027 tag still happens. The Christmas skip is why a 5-working-day sprint that starts Wed 23 Dec ends the next calendar year.

### 2. Experiment harness and landing gate

**Core. Sprint 1.** Status: Done in v1.1.0 (#145). The re-run itself is not run. Accessibility numbers are not measured yet.

**Goal.** Answer-only re-runs on a database the real migrations already built. Before any answer-model call, refuse unless landed/landable embeddings are at least 98% (Ray's bar; see Open decisions). Record per answer: tokens, latency, and cost when the API returns it; otherwise dollars are `unknown`. Also record the accessibility and efficiency metrics in [docs/evals/accessibility-and-efficiency.md](docs/evals/accessibility-and-efficiency.md). Modest-hardware performance is a release metric starting with that plan. A metric the run did not collect is `not measured yet`, not a guessed number. The first configuration is the zero-extra-LLM-calls baseline. Later arms enable one optional module at a time. The CI smoke that runs on every PR is a fixture with no hosted model (see Release engineering). A live ~30-question smoke is weekly or manual, not every push.

**Spec.** [Retrieval widening and answer-only ablation](docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md).

**Depends on.** Item 1 if the harness toggles modules. It may set existing config fields before the manifest exists.

**Exit.**

- The harness accepts `hermes_memory_eval_longmemeval_500` and `hermes_memory_eval_lme500_v102`, and refuses `hermes_memory`, port 5450, and port 5452. Today `scripts/eval_memory.py` uses `_eval\b`, which rejects those names because `_` is a word character (checked 2026-12-03; the spec has the table).
- A fixture with 97 embeddings out of 100 exits before the answer stub. 98 of 100 calls the stub.
- No `--reuse-dsn`. No raw turn text in the JSON.
- The JSON has a key for each accessibility metric. A key the run did not collect is the string `not measured yet`. The machines that run are Ray's Quadro T1000 4 GB and a CPU-only arm on that same host with CUDA hidden, labelled `CPU-only on T1000 host`. The 8–16 GB RAM machine stays **not measured yet** until one exists.

**LOE.** 1 spec day + 2 build days (estimate).

**ROI.** MEM-8's 67–80% incomplete-retrieval claim cannot be re-measured without this. The four empty injections in that pass are why the landing gate exists. That count is MEM-8, not re-counted here.

**Verdict.** Yes.

### 3. Fixed retrieval sweeps

**Core. Sprint 3.** Status: Harness landed in the Sprint 3 sweep-arms PR (arms `vector_k_24`, `vector_k_48`, `cap_2000`, `cap_4000`, `hybrid`, `combined_k48`, plus the existing `tiered_off` condition); the Dec 8, 2026 baseline and the `vector_k_48` and `hybrid` arms are finished on the reused V25 eval database. All judged by `openai/gpt-4o-mini`: baseline 0.662 (331/500), `vector_k_48` 0.664 (332/500), `hybrid` 0.070 (35/500); gold-session coverage 0.706, 0.706 and 0.012. Source: [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json). The gpt-4o-judged baseline (`openai/gpt-4o-2024-08-06`) is also 0.662 (331/500); source: [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json). `vector_k_24`, `cap_2000`, `cap_4000` and `combined_k48` are `not run`. Defaults unchanged. Tag `v1.2.1` not cut; it ships Sprint 2 and Sprint 3 together. This used to sit inside adaptive k. It runs as soon as the harness exists, before quantity rows, lexical search, or routing.

**Goal.** One factor at a time from the v1.0.1 baseline: `vector_k` 12 (code default, `config.py`), injection cap `int(min(max_tokens, 1200) * 0.9)` = 1080 when `max_tokens` is 1200 (`src/hermes_memory/tokens.py`), `tiered_injection` on and off, `retrieval_mode` vector and hybrid. Record `min_similarity` explicitly. The baseline is 0.58, the code default, by the 2026-12-04 decision. 0.55 can be a later labelled arm. Do not change those defaults in this sprint.

**Spec.** [Retrieval widening](docs/superpowers/specs/2026-12-03-retrieval-widening-ablation-design.md) §3.3, the fixed arms only.

**Depends on.** Item 2. Not on items 5–8.

**Exit.** One JSON under `docs/evals/` with gold-session coverage, accuracy by question type, tokens, prefetch p95, and cost or `unknown`, per arm. The v1.1.1 tag does not change `vector_k` or the cap.

**LOE.** 1 spec day + 2 build days (estimate), plus answer-model and judge tokens. Dollars `unknown`. Answer-only on the reused eval database, so the runtime fits in the build days. A fresh ingest does not.

**ROI.** This is the measurement of MEM-8's k=12 and ~1080-token cap, before we build more retrieval. It decides how much of items 6 and 8 are still needed.

**Verdict.** Yes. Running it is the verdict. Flipping a default is not.

### 4. Owner-isolation test and CONTRIBUTING

**Core. Sprint 1.** Status: Done. Test file: `tests/integration/test_owner_delete_isolation.py`. Green CI: the integration job on run [47275656985](https://github.com/rubyrayjuntos/hermes-memory/actions/runs/47275656985/job/144849166681). Split out of the old scale bundle so it lands in v1.1.0. The 10M-turn test stays in item 12. The installer and the free CI jobs are Sprint 0, not here.

**Goal.** A test that owner B's delete does not remove owner A's rows. `CONTRIBUTING.md` states the module flag, the `*_eval` rule, tests first, the next V number, and that Ray merges. Contributor onboarding is part of this item, moved here from the backlog: the page points at [PRINCIPLES.md](PRINCIPLES.md), the [manifest contract](docs/superpowers/specs/2026-12-04-module-manifest-contract.md), and the [accessibility plan](docs/evals/accessibility-and-efficiency.md), and it tells a new person how to add a module without editing the core. The readiness rule still gates actively recruiting. This item writes the onboarding. It does not recruit.

**Spec.** None beyond this section and the rules at the top of this file.

**Depends on.** None for the test. The CONTRIBUTING paragraph names item 1's flag even if the manifest PR is still open; update the paragraph in the manifest PR if the flag name changes.

**Exit.** The test file path and a green CI run of that test. The CONTRIBUTING diff is in the same release tag.

**LOE.** 1 spec day + 2 build days (estimate).

**ROI.** Public-repo trust. Not a MEM-8 accuracy move.

**Verdict.** Yes.

### 5. Typed quantity rows and SQL aggregate

**Core. Sprint 4.** Status: **Partial: date_diff slice in review; count/sum/latest exit open** (branch `feat/sprint4-typed-facts`). Evidence: [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json), see its top-level `scope` note. Flag `quantity_aggregate` defaults off; `quantity_aggregate_routes` defaults to `[date_diff]`. Off is byte-identical to the reference on 500/500. Retrieval completeness is unchanged (353/500 all gold sessions). **Exact SQL match at HEAD: 9/65 routed questions, date_diff only (9/16).** The 19/65 all-routes figure is in `previous_run`, not HEAD. **Derived** flag-on accuracy, from existing judgments via the 49/49 + 16/16 byte-identity checks (not a fresh judged run): 43/65 against 41/65, no category drops.

**Goal.** Rules write counts, amounts, units, currency, and event dates. Prefetch answers count, sum, date-diff, and latest from SQL. No general model per turn. Flag default off until the exit file shows no category regression.

**Spec.** [Typed fact extraction and answer-time aggregation](docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md).

**Depends on.** Items 1 and 2. Migration number is the next free V at merge, V25 only if that is still true.

**Exit.** On the reused LongMemEval `*_eval` database, after a rules backfill of that eval database only: counting, sum, and duration accuracy beside retrieval completeness, JSON path cited. No other category drops against the finished v1.0.1 500 JSON (`not run` until that file exists). Two distinct $15 events do not collapse under `claims_current_key`.

**Exit status.** date_diff: met for this slice (exact SQL 0/16 → 9/16; derived judged temporal-reasoning 12/20 → 14/20). **Counting: unmet, open** (exact SQL 1/7 with all routes; dormant). **Sum (money): unmet, open** (6/16 with all routes; dormant). **Duration: unmet, open** (1/17 with all routes; dormant). **Latest: unmet, open** (2/9 with all routes; dormant). The all-routes judged run regressed multi-session 19/32 → 16/32. All from [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json).

**LOE.** 1 spec day + 2 build days (estimate). A rules backfill of rows that are already stored is not a fresh ingest. If it turns into one, the JSON rides the next tag.

**ROI.** MEM-8: about 92% of multi-session misses are counting, sum, or duration, and 0 of 230 evidence turns have claims. SQL does not fix a turn the retriever never returned (items 3, 6, and 8).

**Verdict.** Yes.

### 5b. Sprint 4b: make sum/count/latest accurate enough to inject

**Follow-up to item 5. In progress.**

**Sprint 4b status (2026-12-12): steps 1–2 done, step 3 awaiting Ray's go.** Branch `feat/sprint4b-quantity-routes`. Exact SQL match, before → after ([`2026-12-12-sprint4b-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-12-sprint4b-quantity-exit.json), `previous_run.aggregate_routes` → `aggregate_routes`):

| Route | Exact match | Injected but wrong |
|---|---|---|
| count | 1/7 → 2/7 | 3 → 1 |
| sum_money | 6/16 → 7/15 | 8 → 1 |
| sum_duration | 1/17 → 3/17 | 11 → 1 |
| latest | 2/9 → 2/9 | 2 → 2 (not proposed) |

Proposed for the judged run: `quantity_aggregate_4b` (date_diff, count, sum_money, sum_duration). It answers and judges only the 6 questions with new bytes, estimate $0.0313 (`judged_accuracy_flag_on`). Every other question carries its existing judgment by `injected_sha256`. The default stays `[date_diff]` until that run shows no question type dropping.

**Goal.** Make the dormant count, sum (money), duration and latest routes accurate enough to add back to `quantity_aggregate_routes`, and cover distinct-thing counts, implicit single events, and running totals of two different things.

**Current exact SQL match** (all routes, [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json), `previous_run.aggregate_routes`): count 1/7, sum_duration 1/17, sum_money 6/16, latest 2/9. Judged with all routes on: 40/65 against 41/65 flag off; multi-session 19/32 → 16/32 (`judged_accuracy_flag_on.all_routes_run`).

**Bar.** With those routes on, no judged regression on any question type against the flag-off baseline, with the JSON path cited. `quantity_aggregate` stays default off until then.

### 6. Lexical arm and recency as its own RRF list

**Core. Sprint 5.** Status: Not started.

**Goal.** Postgres `tsvector` on the served vector path, `lexical_arm` default off, plus recency as its own RRF list. Not a revived weighted sum (`docs/CORRECTIONS.md` #8). `ts_rank_cd` is not Okapi BM25. Current-and-previous rendering for knowledge-update stays behind the same flag rule.

**Spec.** [Temporal signal, lexical retrieval, and supersession](docs/superpowers/specs/2026-12-03-temporal-lexical-retrieval-design.md).

**Depends on.** Items 1 and 2.

**Exit.** Flag on: a turn under `min_similarity` with an exact rare token is returned for that owner only. The block stays inside the cap. Coverage JSON against flag off. Lexical p95 is reported; the spec's 30 ms figure is a target (`not run`). The v1.4.0 default flag is false.

**LOE.** 1 spec day + 2 build days (estimate).

**ROI.** MEM-8 retrieval incompleteness is 67–80% of misses. Names and amounts are exact tokens.

**Verdict.** Yes.

### 7. Question-type routing

**Core. Sprint 6.** Status: Not started.

**Goal.** Keyword routes: `count`, `sum`, `date_diff`, `latest`, `lookup`. Lookup keeps today's path. A learned router is item 11 and has to beat these keywords.

**Spec.** Routing section of the [typed-fact spec](docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md) and the [competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §4.3.

**Depends on.** Item 5 for the aggregate routes. Item 2 to score misroutes.

**Exit.** Agreement with a hand-labeled route file cut from the finished 500. No lookup accuracy drop versus unrouted. Counting questions are the ones that receive the aggregate line when the flag is on. Temporal and knowledge-update routes are `not run` on the MEM-8 181, which has none of those questions.

**LOE.** 1 spec day + 2 build days (estimate).

**ROI.** Stops lookup questions paying a wide path. No MEM-8 misroute count exists.

**Verdict.** Yes.

### 8. Adaptive k

**Core as a measurement. Sprint 7.** Status: Not started.

**Goal.** After the fixed sweeps, add a stop rule: raise k until the similarity gap falls or the last batch adds no new session. Tiered pointers hold the tail. Do not change the default k or cap in this sprint.

**Spec.** Adaptive-depth section of the [competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §4.4. Same-session quantity packing, if used, waits on item 5.

**Depends on.** Items 2 and 3. The fixed arms are already recorded.

**Exit.** Adaptive-arm JSON with coverage, accuracy, tokens, and p95. An arm over the graph-layer 300 ms budget at 10k turns is reported and is not the default. The 10k cell is `not run` until that corpus exists.

**LOE.** 1 spec day + 2 build days (estimate), plus answer-model spend (`unknown` $). Answer-only, so the runtime fits.

**ROI.** A stopping rule instead of guessing another fixed k. Item 3 already answered "is 12 too small."

**Verdict.** Yes for the measurement. Not for a silent default change.

### 9. One cached query-time extraction pass, counting questions only

**Optional. Sprint 8.** Status: Not started.

**Goal.** If a counting question still has no quantity rows after rules and retrieval, one extraction pass over the candidate turns, SQL for the count, cache with the span ids scanned. Second pass: no model. Not lookup, sum, or temporal. Not the default prefetch. Whether this may exceed 300 ms is an open decision.

**Spec.** Retrieval spec §3.4, narrowed to counting. [Phase 2 notes](docs/superpowers/specs/2026-12-03-phase2-small-models-design.md) if the pass is a small model.

**Depends on.** Items 2, 3, 5, 7, and 8. Start only if the sweep JSON shows a counting residue the rules did not fill.

**Exit.** First pass: model calls ≤ counting questions. Second pass over the same span ids: 0. A cached count does not cover spans that were not scanned.

**LOE.** 1 spec day + 2 build days (estimate). Model dollars `unknown`.

**ROI.** MEM-8: only 3 (tiered off) and 1 (tiered on) misses had every evidence turn and still failed. The residue may be small. That is why the sprint tag is skippable.

**Verdict.** Maybe.

### 10. Docs-as-memory

**Optional. Sprint 9.** Status: Not started.

**Goal.** Deterministic Doc/Section/Symbol/ConfigKey graph linked to today's File/Imports ingest. No LLM, no supersession, commit-stamped. `doc_tools` default off. This repo first.

**Spec.** [Docs as memory](docs/superpowers/specs/2026-12-03-docs-as-memory-design.md).

**Depends on.** Item 1. Not on items 5–9.

**Exit.** Fixture `doc_config` returns path and commit, not another owner's conversation. No secret-like config value in graph properties. No LLM call in the test.

**LOE.** 1 spec day + 2 build days (estimate). If the parsers do not fit, extra labels ride to the next patch.

**ROI.** Not the 49 multi-session misses. Contributor-facing doc search.

**Verdict.** Maybe.

### 11. Phase 2 small models, one at a time, including the background curator

**Optional. Sprint 10.** Status: Not started. One model per patch.

**Goal.** Local ONNX on a T1000 (4 GB) plus CPU, beside nomic, only where rules lost. Order: router head only if it beats item 7; salience head only if it beats `_is_noise` without dropping short facts; GLiNER-small; MiniLM-L6 reranker; DeBERTa-v3-small NLI. `bge-reranker-v2-m3` is out (568M parameters, cited in the Phase 2 note).

The curator is last in this sprint. It runs in GPU idle time, never on the prompt path, and maintains a rebuildable derived table: orphan and broken-row repair (#118's missing Turn vertices are the example; that fix is merged in #133, `8f7e95f`; leftover rows were not re-counted), typed facts ahead of a question, supersession marks, session and topic summaries, dedupe, and decay. Each derived row has source turn ids, a rule or model version, and summary plus hash only. Letta sleep-time agents are the prior art and they use a general LLM ([competitor comparison](docs/superpowers/specs/2026-12-03-competitor-memory-comparison.md) §2.3).

**Spec.** [Phase 2 small models](docs/superpowers/specs/2026-12-03-phase2-small-models-design.md).

**Depends on.** Items 1, 2, and 5 before GLiNER or the curator writes quantity rows. Item 7 before a learned router replaces keywords.

**Exit.** Per patch, a `docs/evals/` JSON with device, p50/p95, RSS, and the delta against the rule. Blank latency stays blank. Curator: delete the derived table, rerun, row count matches; deleting a source turn deletes its derived rows; prefetch does not call the curator.

**LOE.** 1 spec day + 2 build days per model (estimate). Six of those if the curator ships too. GPU p95 is `not run` until a T1000 is actually run. That wait is not agent time, and it does not move the Mon 1 Mar 2027 end of the window. A patch without a JSON does not claim the model.

**ROI.** Residue after items 3, 5, 6, and 8. MEM-8 does not by itself justify five models.

**Verdict.** Maybe. The curator stays Maybe even if one reranker later becomes Yes.

### 12. Throughput, poisoning, retention, and the 10M-turn test

**Optional. Sprint 11.** Status: Not started. The 10M-turn test is the last checkbox. v1.10.0 can ship without it. The Wed 17 Mar 2027 date is agent time for the harness. It is not a loaded 10M corpus. Ingest at that scale is DB-write bound and is outside the 2 build days.

**Goal.**

- Write throughput. Ray describes ingest as DB-write bound at about 600 s per question. **No source file in this repo.** Confirm or replace it with a named profile log. Update 2026-12-05: the full C3 profiles (on Ray's machine, summarised in [RUNBOOK](docs/evals/longmemeval/500_run/RUNBOOK.md#full-c3-run-2026-12-04-to-2026-12-05-measured-mixed-prepost-v25)) show the cost is the per-turn graph write (`graph_flower`, about 633 to 640 of 685 to 693 ms/turn). Before V25, it grew with database size. Update 2026-12-07: the clean V25 baseline (summarised in [RUNBOOK](docs/evals/longmemeval/500_run/RUNBOOK.md#clean-v25-full-c3-run-2026-12-05-ingest-baseline)) measured `graph_flower` at 65.12 to 65.91 of 121.6 to 122.6 ms/turn. Per-question ms/turn still grows with database size (first-eight mean 79.5–82.9, last-eight mean 160.5–162.4). Work is batched writes and `COPY`, plus async graph and embed writes, on item 1's batch interface.
- Memory-poisoning guard. Extend `tests/test_prompt_injection_safety.py`. No spec yet; name the check in the PR.
- Deletion and retention, with the owner-isolation test from item 4 still green.
- Live re-embedding when `embed_model` changes. Item 1's manifest already records the version.
- HNSW tuning and owner partitioning. The 10M-turn p95 is the last exit, `not run` until the corpus and the machine are named. Graph-layer 10k-turn budget: [2026-11-14 graph layer](docs/superpowers/specs/2026-11-14-graph-layer-design.md) §6 and §9. That 10k number is a target, not a result in this file.

**Depends on.** Item 1 for batched writes. Item 4's isolation test must stay green.

**Exit.** v1.9.0: the profiled seconds-per-question log, the poisoning test, and retention docs. v1.9.1: the 10M report, or no tag.

**LOE.** 1 spec day + 2 build days per slice (estimate): throughput, poisoning, retention, re-embed, then a separate slice for the 10M harness. The ingest itself is `unknown` wall-clock.

**ROI.** Scale and abuse resistance, not the MEM-8 49 misses.

**Verdict.** Maybe. Do not block earlier releases on a corpus that does not exist.

## Release engineering / CI-CD

Audit date 2026-12-03, updated 2026-12-04 from `.github/workflows/ci.yml` and `.github/workflows/librarian-health.yml` after #131. The GitHub settings page was not re-read. Ray's decision the same day is that the seven job names in the honesty log are the protected set.

### What exists

| Piece | Where | What it does |
|---|---|---|
| CI on pull requests, on push to `main`, on tags `v*`, and a daily cron `17 3 * * *` | `.github/workflows/ci.yml` | Not on push to other branches. A PR from a feature branch still runs CI. |
| Lint | `ci.yml` job `lint`, check name `ruff + mypy` | `ruff check` on `src`, `tests`, and the CI helper scripts named in the workflow, a write-path log grep, and `mypy`. Install is `pip install -e ".[dev]"`. |
| Property tests | `ci.yml` job `property` | `pytest tests/property` on Python 3.11 and 3.12. Check names `property tests (py3.11)` and `property tests (py3.12)`. |
| Integration from a fresh database | `ci.yml` job `integration`, check name `integration (pgvector service)` | Builds `docker/Dockerfile` as `hermes-memory-postgres:ci` (the project's AGE + pgvector image), starts it empty as `hermes_test`, runs `scripts/migrate.py`, then `pytest --migrate` for integration, store, and idempotent tests. A grep refuses `hermes_memory` in two test files. |
| Nightly embed smoke | `ci.yml` job `nightly-ollama-e2e` | `if: github.event_name == 'schedule'` only. Installs Ollama, `ollama pull nomic-embed-text`, runs `hermes-memory-verify --require-embed`. No paid model API. It does spend runner minutes and a model download. |
| Clean-venv wheel | `ci.yml` job `wheel`, check name `wheel (clean venv)` | Added in #131. Builds the wheel and installs it in an empty venv. Uploads `dist/*.whl`. Runs on pull requests, pushes to `main`, and `v*` tags. Skips the daily cron. |
| Schema from zero, upgrade, rollback | `ci.yml` job `schema`, check name `schema (fresh AGE)` | Added in #131. Migrations from zero on the AGE image, then upgrade from tag `v1.0.1` and rollback. That previous-tag argument stays `v1.0.1` until the v1.1.0 cut. Same triggers as the wheel job. |
| Tag release | `ci.yml` job `release`, check name `GitHub Release` | On `refs/tags/v*`, after lint, property, integration, `wheel (clean venv)`, `schema (fresh AGE)`, and `release gate (static)`. Checks the tag equals `v` + `pyproject.toml` version and that `CHANGELOG.md` has `## [$VERSION]`. Publishes a GitHub Release and attaches `dist/*.whl` from the clean-venv job. It does not publish that wheel to a package index. |
| Daily health smoke | `.github/workflows/librarian-health.yml` | Cron `0 9 * * *` and `workflow_dispatch`. Builds `docker/Dockerfile` (AGE + pgvector) and migrates `hermes_ci_health` on `127.0.0.1:5432`. The job creates that database and throws it away. It is not the operator database on port 5452, and it is not port 5450. On failure it opens a GitHub issue with `secrets.GITHUB_TOKEN`. |
| Operator release gate | `scripts/release_gate.py`, `ci.yml` job `release_gate`, check name `release gate (static)` | Default is offline static checks. The static command is the CI job (#131) on pull requests, pushes to `main`, and `v*` tags. `--live --execute` installs, verifies, uninstalls, and reinstalls in a temporary venv and temporary `HOME` against a release-gate database. It refuses ports 5450 and 5452. The live mode is not a CI job. |
| Eval DSN guard | `scripts/eval_memory.py`, `scripts/eval_golden_conversation.py` | Refuse a DSN unless the name matches `_eval\b` or `hermes_release_gate_`. The `_eval\b` form rejects `hermes_memory_eval_longmemeval_500`. Item 2 fixes the new harness. These scripts are not a CI job. |
| Release criteria | `RELEASE_CRITERIA.md` | A destination table, not a workflow. Its status snapshot is `origin/main` at `58e2662` (2026-09-08). It says a human-judged golden set in CI is Production (`RQ-PROD-1`) and does not block an MVP cut. Re-read before treating a row as closed. |
| "Required checks" | `scripts/pr-wait-and-fix.sh` | The comment says wait for property and integration, and continue if the watch times out or the checks are not required. That is not proof of branch protection. |

Other workflows (`opencode-*.yml`, `pr-review-autofix.yml`) are review bots. They read `secrets.MODEL_API_KEY` and `secrets.GITHUB_TOKEN`. They are not the test gate. No workflow file contains a key value. The benchmark smoke, when it needs a model, should use the existing secret **name** `MODEL_API_KEY` and must not print it.

### Gaps

| Gap | LOE (estimate) | ROI | Verdict | Money |
|---|---|---|---|---|
| Protecting the seven job names on `main`, and protecting `v*` tags against update or deletion, are GitHub settings. The settings page was not re-read on 2026-12-04. Ray's decision that day names the seven jobs as the protected set. Tag protection is still his settings step. | S, Ray's click | Red CI blocks merge. An existing tag cannot be moved. | Yes | No runner cost. |
| CI on push to feature branches, not only PRs and `main`. `ci.yml` `push.branches` is `[main]` plus tags. | S, under 1 agent-day | Agents see red before opening a PR. Duplicates PR CI if both run. | Maybe | Doubles runner minutes on branches that also open PRs. Prefer PR CI plus the daily cron unless a branch sits unpushed as a PR. |
| ~30-question benchmark smoke. Not in CI. | M, 2–3 agent-days, mostly item 2 | A standing signal that retrieval did not fall over. | Yes, split in two | **The fixture smoke (stub model, no `MODEL_API_KEY`) is runner minutes and belongs on every PR. A live answer-model smoke reads `secrets.MODEL_API_KEY` and costs money per run. Do not put the live one on every push or PR.** Weekly schedule or `workflow_dispatch` only. |
| Nightly or weekly longer benchmark (the widening arms, not 30 questions). The existing nightly job is Ollama embed verify, not LongMemEval. | M, 2–4 agent-days | Trend on the MEM-8 categories without blocking a PR. | Maybe | **Live arms cost answer-model and judge tokens every night. Weekly `workflow_dispatch` default, not a nightly, until a dollar figure exists (`unknown` now).** The Ollama nightly already spends a model download and runner time; leave it. |

#131 landed the free gaps: clean-venv wheel, migrations from zero, upgrade from `v1.0.1` and rollback, `release gate (static)` in Actions, the health smoke on the AGE image, and the wheel attached to the GitHub Release. The previous-tag argument stays `v1.0.1` until the v1.1.0 cut. Protecting those seven check names, and protecting `v*` tags, remain Ray's settings steps. The paid smokes stay off the PR path. Item 3's sweeps are Sprint 3, not the every-PR smoke.

## Landed

**#118 agtype parameter binding.** Merged in #133 (`8f7e95f`). Graph string values are bound as an agtype map. MEM-8 said 1,587 of 5,047 turns containing `$` lacked a Turn vertex. That count was not re-queried. The Sprint 1 landing gate counts embeddings (`embedding IS NOT NULL`), because the answer path is vector-only. Item 11's curator may still repair leftovers. It does not replace the fix.

## Backlog

Unordered. Optional. LOE is an estimate. An agent does not start one unless Ray pulls it into a sprint.

| Item | LOE (estimate) | ROI | Verdict |
|---|---|---|---|
| Branded CLI installer in an isolated venv | Shipped in v1.0.2 (#138). `hermes-memory-install` is the front door. The manifest can teach it new flags later. | The front door for v1.0.2. | Done in Sprint 0 |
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
| Contributor onboarding and one reference module | Moved into Sprint 1. The reference module is item 1's fixture. Onboarding is item 4. No new lane, so the Tue 22 Dec 2026 date stays. Work that does not fit rides the next tag. Active recruiting still waits on the readiness rule. Use `good first issue` and `help wanted` (the labels that exist) once Ray wants them on cuts. | A person can copy a module and follow a page. | Yes, in Sprint 1 |
| A second public roadmap | — | This file is the public roadmap. Do not write another. | No |

**Backup-hygiene notes.**

- `pg_dump` restoring AGE with a stale namespace OID: Ray's report. Not re-tested. No source file.
- HTTP embed prefixes: `Embedder.embed_texts` applies `_nomic_prefix` before the local/HTTP split (`src/hermes_memory/embed.py`). On this branch the HTTP request receives the prefixed string. Re-read before patching.
- `HYBRID_AGE_EMBED_URL`: `load_dotenv_files` does `setdefault` for every `HYBRID_AGE_*` key (`config.py`). Reproduce the miss before changing the loader.

## Open decisions

Ray decides these. Agents do not.

1. Landing gate: decided 2026-12-04. Use embedded turns (`embedding IS NOT NULL`), because the answer path is vector-only. Turn vertices are not the gate.
2. Baseline `min_similarity`: decided 2026-12-04. Use the code default, 0.58, so the benchmark reflects what users get. 0.55 can be a later labelled arm. The harness records 0.58 on the baseline.
3. May a query-time model on a counting question exceed the 300 ms prefetch budget? Item 9 assumes yes, as a separate arm, not the default path.
4. Does a bare `$` mean USD, and is "three times" one row with `count_value = 3`? The typed-fact spec drafts yes. That draft is not a decision.

## Honesty log

- Finished LongMemEval-S accuracy on all 500: measured on the reused V25 eval database (Dec 8, 2026), answer model `anthropic/claude-sonnet-5`. Baseline 0.662 (331/500) with both the gpt-4o-mini and the gpt-4o judge; `vector_k_48` 0.664 (332/500) and `hybrid` 0.070 (35/500), both gpt-4o-mini judged. Sources: [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json) and [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-baseline-gpt4o.json).
- Ingest seconds per question: the ~600 s note is still unsourced. The clean V25 full C3 run (2026-12-05, baseline) measured 7,327.879 to 7,394.915 s of question wall time per shard for 125 questions, about 58.6 to 59.2 s per question per shard with four shards in parallel, and `TIME_FULL_C3_V25 real=7402.552` s overall (~2 h 3 m). The mixed pre/post-V25 run the same day measured 41,762 to 41,882 s of question wall time per shard (~334 to 335 s per question) and is not the baseline. Summaries are in [RUNBOOK](docs/evals/longmemeval/500_run/RUNBOOK.md#clean-v25-full-c3-run-2026-12-05-ingest-baseline) and [RUNBOOK](docs/evals/longmemeval/500_run/RUNBOOK.md#full-c3-run-2026-12-04-to-2026-12-05-measured-mixed-prepost-v25); the profile files stay on Ray's machine.
- 2 h full-ingest target: **met**, accepted by Ray on 2026-12-07. The clean V25 run finished in `real=7402.552` s (~2 h 3 m). Timing work is settled for now. QA and accuracy on that ingest are **not measured yet**.
- T1000 latencies: `not run`.
- Dollar cost of a sweep arm: answer-model cost per arm (`answer_cost_usd`, Dec 8, 2026): baseline $2.307908, `vector_k_48` $2.307616, `hybrid` $1.629144. Source: [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json`](docs/evals/longmemeval/500_run/artifacts/committed/2026-12-08-sprint3-sweeps-mini-baseline.json). A live 30-question smoke: `unknown`.
- Required checks: on 2026-12-04 Ray decided the seven CI job names are the protected set (`ruff + mypy`, `property tests (py3.11)`, `property tests (py3.12)`, `integration (pgvector service)`, `wheel (clean venv)`, `schema (fresh AGE)`, `release gate (static)`). This file did not re-read the GitHub settings page.
- LOE ranges: estimates, 2026-12-03. Not velocity data.
- Accessibility and efficiency metrics (LLM calls per 100 turns, cost per correct answer, peak RAM, peak VRAM, CPU-only, offline, retrieval latency, ingestion throughput, bytes off the machine, per-module accuracy gain): not measured yet. See [docs/evals/accessibility-and-efficiency.md](docs/evals/accessibility-and-efficiency.md).
