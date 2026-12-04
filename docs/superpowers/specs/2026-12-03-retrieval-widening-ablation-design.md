# Retrieval widening and answer-only ablation — design

**Status:** draft v0.1, 2026-12-03. Design only. No harness code in this change. Not approved.

**Builds on:** the graph-layer spec v0.5.1 §6 and §9 (shadow before serve, `retrieval_mode` default `vector`, p95 ≤ 300 ms), dev spec Spec 8 (tiered injection, default `true` after gate G8 on 2026-11-25), and the typed-fact spec written beside this file. Spec 8's own non-goal was "no change to retrieval." This spec is that deferred change. It does not reopen G8 from a partial run.

## 1. Problem

On the served path, both the tiered-on and tiered-off conditions of the in-progress LongMemEval-S run took the vector branch. That matches the code on v1.0.1:

- `HybridAgeConfig.retrieval_mode` defaults to `"vector"` (`config.py`).
- `prefetch` sets `paths = []` because `format_span_injection` does not read graph paths (`provider.py`, the comment immediately above that assignment).
- `retrieve_hybrid` runs only when `retrieval_mode == "hybrid"`. The `else` branch calls `format_span_injection` for tiered on and for tiered off. Tiering changes rendering, not the candidate set.
- `vector_k` defaults to 12. `min_similarity` defaults to 0.58. The in-progress run's user config used 0.55. Those are different. The ablation must set the value; it must not assume the code default was what the run used.
- The injection cap is `injection_token_cap`: `int(min(max_tokens, 1200) * 0.90)`. With `max_tokens` 1200 that is 1080. `_budget_seeds` estimates cost from the first 400 characters and starts from 40 tokens of overhead. `format_span_injection` then packs the selection again, with neighbor bodies of 300 characters and a 0.3 reserve fraction. The ~1,390 prompt tokens in the run include the question and the system wrapper. 1080 is the memory-block cap, not the whole prompt.
- Neighbors are the previous and next span in the same `(agent_identity, session_id)` ordered by `(ts, id)` (`Store.conversations_neighbors`). That is ±1 turn, not the rest of the session.
- `tiered_injection` defaults to `True` after G8 (`config.py`). The comment in the tiered-off branch of `prefetch` still says "Off (default)". The comment is stale. The dataclass default is on. The in-progress run compared both on purpose. On that 181-question slice, tiered on injected fewer turns (mean 5.9 vs 7.2) and scored 121/181 against 128/181. That slice has no temporal, knowledge-update, or assistant questions, and the run was still in progress. It is a reason to remeasure, not a reason to flip the default in this spec.

The same slice attributed most multi-session misses to missing evidence rather than to a model that had the evidence and could not add. Widening is the larger lever. Aggregation SQL (typed-fact spec) fixes the small complete-evidence remainder and does nothing for a turn that was never retrieved.

Four questions in that slice had an empty injection. The note infers generation ran before that owner's rows had landed. The harness has to refuse that race.

## 2. Principles

1. **Compute-aware memory.** This ablation spends answer-model and judge tokens, which are the expensive calls, and spends them once per condition on questions that already have embeddings. It does not re-embed, does not re-run per-turn LLM extraction, and does not call a model to decide the condition. A query-time extraction condition exists as one explicit arm (§3.4) and is off in every other arm.
2. **Answer-only on a database the real migrations already built.** The corpus stays. Conditions change retrieval and rendering flags. They do not reload LongMemEval.
3. **Throwaway `*_eval` databases only.** The harness refuses any other name. It has no `--reuse-dsn` flag. It does not connect to `:5450` / `hermes_memory` or `:5452` / `hermes_memory_installed`.
4. **Do not change defaults from this document.** `retrieval_mode` stays `vector`. `tiered_injection` stays `true` until a finished ablation, judged like G8, says otherwise. Spec 8's G8 pass (two graders, 30 multi-span questions plus 5 controls, `docs/evals/t84c_final_report.json`) is a different test. A partial LongMemEval slice does not overrule it.
5. **No raw text in the result log.** Per question: question id, condition name, span ids, aggregate numbers, token counts, latency, dollar cost if the provider returns it, judge label. The question text is already in the benchmark file. Turn text is not copied into the JSON.
6. **Tests first** for the harness guards (DSN refusal, landing gate, answer-only refusing writes).

### Verified harness mismatch

`scripts/eval_memory.py` refuses a DSN unless it matches `_eval\b` or `hermes_release_gate_`. Python `\b` is a boundary between a word character and a non-word character, and `_` is a word character. Checked 2026-12-03:

| Database name | Current regex |
|---|---|
| `hermes_memory_eval` | matches |
| `longmemeval_eval` | matches |
| `hermes_memory_eval_longmemeval_500` | does **not** match |
| `hermes_memory` | does not match |
| `hermes_release_gate_x` | matches, via the second alternative |

The in-progress database name from the notes would be refused by the harness that exists today. This spec's predicate is different, and it drops the `hermes_release_gate_` alternative.

## 3. Design

### 3.1 Which database

An eval database name matches `(^|_)eval($|_)`. `hermes_memory_eval_longmemeval_500` matches (the segment `eval`). `hermes_memory` does not. `hermes_release_gate_*` does not match this harness, even though older scripts allow it.

The database must already exist and must have been created empty and migrated with this repo's `sql/migrations` (the provider's `apply_pending_migrations` path). The harness checks `schema_migrations` (or the table `apply_pending_migrations` actually writes; the implementer reads that helper and asserts the head revision) and refuses to run if the head migration is missing. It does not apply migrations itself. Applying migrations is a write, and this harness is answer-only.

If the existing LongMemEval database name fails the segment test, the operator creates a new database whose name passes, on the eval Postgres only, by dumping and restoring **from that eval database to the new eval database**. Restoring from `:5450` or `:5452` is a refusal. This design does not perform that copy.

### 3.2 Landing gate

Before the first answer-model call, once per run:

- `landable` = rows in `conversations` for the eval owner that have non-empty content and were admitted by the same noise rule the ingest used.
- `landed` = those rows with `embedding IS NOT NULL`.
- Refuse the run when `landed / landable < 0.98` or when `landable = 0`. Print the two counts and exit non-zero. Do not call the answer model.

Turn-vertex coverage is a diagnostic line, not the gate. Issue #118 (turns containing `$` missing a `:Turn` vertex; the fix was on another branch, not on this `main`) means a vertex gate would fail a database that is otherwise searchable. Report the vertex fraction. Do not block on it until that fix is on `main` and the database has been re-ingested.

`conversations.drain_status` is the prospective C–F flag. It is not this gate. The passport anti-join is not this gate. Landing here means "the row that retrieval reads has a vector."

A harness that answers while ingest is still running is out of scope. The four empty injections are the reason: generation and landing overlapped. This plan runs only after the gate passes.

### 3.3 Conditions

One factor at a time, from a recorded baseline, plus one combined arm. Not a full factorial. Each arm is an answer-only re-run of the same question ids.

**Baseline.** `retrieval_mode=vector`, `vector_k=12`, cap 1080, neighbors ±1, hybrid off, and **two** tiered settings: `tiered_injection=true` (code default) and `false` (the run's other arm). `min_similarity` is an explicit parameter of the run, recorded in the JSON. The first baseline uses 0.58 (code default). A second baseline row uses 0.55 only because the in-progress run did, so the new numbers can be compared with that slice. Do not add further similarity values until those two are in.

**One-factor arms**, each changing one knob from the 0.58 / tiered-on baseline:

| Knob | Values | What it costs beyond the answer model |
|---|---|---|
| `vector_k` | 24, 48 | more ANN hits; local embed of the query once (already paid) |
| injection cap | 1080 (baseline), 2000, 4000 | answer-model input tokens. Raising the cap above 1080 requires raising `INJECTION_HARD_CAP` inside the harness process. The installed default stays 1200/1080. Spec 8's rule (pointer tokens are carved out of the cap, never added on top) still holds inside whatever cap the arm set. |
| neighbors | none, ±1 (baseline), same-session quantity rows | the third value renders `quantity_span` summaries for the hit's session, not the session's raw turns. It depends on the typed-fact spec. If that table is empty, the arm is skipped and recorded as skipped. |
| `retrieval_mode` | `vector` (baseline), `hybrid` | hybrid adds claim ANN, linking, and the two-hop walk. It does not add an LLM. It is legal only when the database has claims; the arm records claim-row count. |
| `tiered_injection` | `true` (baseline), `false` | rendering only. The `false` arm is the one-factor pair, not a default change. |

**Combined cheap arm.** `vector_k=48`, cap stays 1080, tiered on (so the extra hits become pointers rather than full spans), neighbors ±1, lexical arm on if the temporal/lexical spec has landed, hybrid off. This is the arm that asks whether widening inside today's token cap is enough. It is one arm, not a search.

Every arm records, per question and as a run total:

- answer-model input tokens, output tokens, and the provider's reported cost when the API returns it. If the API does not return a cost, record tokens and leave dollars null. Do not compute a dollar figure from a price sheet in the harness.
- judge tokens and judge cost, same rule. The in-progress run used the official LongMemEval judge (`gpt-4o-2024-08-06`, `evaluate_qa.py`) and `claude-sonnet-5` at temperature 0. The harness records the model ids it actually called. A different model is a different condition, labeled as such, and is not compared to Zep's published gpt-4o numbers as if they shared a setup.
- embed latency (local, money cost 0) and prefetch latency, p50 and p95.
- spans injected, sessions injected, sessions in the question's gold evidence if the benchmark file lists them, and whether the gold sessions were a subset of the injected sessions. That last ratio is the retrieval-completeness number. Accuracy is reported beside it, split by the benchmark's question type and by the local route (`count`, `sum`, `date_diff`, `latest`, `lookup`) once the router exists.

The graph-layer p95 ≤ 300 ms at 10k turns still applies to any arm that is a candidate for the default. An arm that exceeds it can still be reported. It cannot be proposed as the new default in the same report.

### 3.4 Query-time extraction arm (one condition, off everywhere else)

This is the compute-aware alternative to extracting every turn with an LLM, which is what Zep, Mem0, and A-MEM do (see the comparison doc).

For a question the router marks `count`, `sum`, `date_diff`, or `latest`, and only when the typed-fact SQL returns no rows or a coverage stamp says the scanned span set is smaller than the retrieved span set:

1. Retrieve wide with vector plus the lexical arm (k as in the combined cheap arm). No model in this step.
2. Run **one** extraction pass over those candidate turns only. The pass is the rules extractor first. A model or a Phase 2 small model runs only on candidates the rules abstained on, and only for this question type.
3. Compute the aggregate in SQL.
4. Write the typed rows back to `quantity_span` with `extractor` set to the pass that produced them, and write a coverage row: owner, question-id hash (not the question text), span ids scanned, extractor version. A later question may reuse the rows and must not treat them as complete for spans that were not in the stamp.
5. The second time the same spans are scanned, the model is not called.

This arm's latency is reported on its own. It is not required to meet 300 ms, because a model call cannot. It is not the default prefetch. The graph-layer rule "model extraction is not on the prompt path" still holds for `lookup` and for every arm except this one. The divergence is explicit: a single cached pass is allowed on an aggregate question that the stored rows cannot answer, because paying it once per such question is the point of compute-aware memory, and paying it on every ingested turn is the cost this design refuses.

The coverage stamp prevents a partial sum from becoming a grounded complete answer. Rows written by this arm are usable for later sums only together with their span set. A wider retrieval that finds a new span invalidates the cached total and extracts the new span only.

### 3.5 Costs to publish in the report

For each condition, one table:

- questions run
- answer tokens in / out
- judge tokens in / out
- prefetch p50 / p95
- retrieval completeness (gold sessions covered)
- accuracy overall and by question type
- model calls at extraction time (0 for every arm except §3.4, and for §3.4 the count of model calls, which must be ≤ the number of aggregate questions, and lower on a second run over the same database)

No condition re-embeds the corpus. If an implementer finds the embeddings missing, the landing gate already refused the run.

## 4. Migration and rollout

No migration in this spec. The quantity table, if present, is the typed-fact spec's migration. The lexical column, if present, is the temporal/lexical spec's migration.

The harness is a new script under `scripts/`, tested before it is allowed to call a model. It refuses:

- a DSN whose database name fails §3.1
- a DSN whose host/port is 5450 or 5452, even if the name matches
- any flag named `reuse-dsn` or `reuse_dsn` (the parser rejects the argument)
- a run whose landing gate fails
- a run that would `INSERT` or `UPDATE` `conversations` (answer-only). The §3.4 arm may insert `quantity_span` and coverage rows. The connection role used by the other arms should not have insert on `conversations`. If the eval role is a superuser, the test is a code-level assertion that those arms do not call the write methods, plus a count of `conversations` rows before and after.

Defaults in `config.py` do not change in the implementation that follows this spec. The report can recommend a default change. The recommendation is an owner decision, the same shape as G8.

## 5. Test plan

Failing tests first:

1. DSN database `hermes_memory` → `SystemExit` before any connect.
2. DSN database `hermes_memory_eval_longmemeval_500` → accepted by **this** harness's predicate (the old `\b` regex is asserted, in a comment and a separate test, to reject it, so the two predicates are not silently "fixed" into each other).
3. DSN host port 5452 with a legal name → refused.
4. `--reuse-dsn` → argparse error.
5. A fixture owner with 100 landable rows and 97 embeddings → exit before the answer-model stub is called. 98 embeddings → the stub is called.
6. Answer-only arm: `conversations` count unchanged.
7. §3.4 arm: first run calls the model stub at most once per aggregate question; second run over the same spans calls it zero times; a new span in the candidate set calls it only for that span.
8. The JSON writer, given a turn body in the result object, raises. A test feeds it a body and expects the raise. That is the "no raw text" guard.

The accuracy report itself is not a unit test. It is the artifact under `docs/evals/`, with the model ids and the git SHA.

## 6. Open questions

1. The 0.98 landing fraction is the owner's bar. Confirm it applies to embeddings and not to Turn vertices (this draft assumes embeddings, because of #118).
2. Should the 0.55 baseline be kept once the 0.58 numbers exist, or was 0.55 an accident of the user config?
3. The combined arm uses k=48 inside a 1080 cap with tiered pointers. If pointers were the reason tiered-on scored lower on the partial slice, this arm will show it. Confirm the judge stays the official `evaluate_qa.py` and is not replaced by a cheaper judge for the sweep.
4. Is the §3.4 model allowed to be a hosted LLM, or only a Phase 2 ONNX model on the T1000? This draft allows either, recorded by name, and prefers the ONNX model once it matches rules-plus-hosted on a labeled slice.
5. The partial slice cannot score temporal or knowledge-update. Those question types wait for the rest of the 500, or for a finished export. Do not fill them with estimates.

## Changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 0.1 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | Answer-only ablation, landing gate, one-factor widening, one cached query-time extraction arm. Defaults unchanged. |
