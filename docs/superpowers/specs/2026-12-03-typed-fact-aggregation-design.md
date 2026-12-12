# Typed fact extraction and answer-time aggregation — design

**Status:** v0.3, 2026-12-11. Implemented on `feat/sprint4-typed-facts` behind `quantity_aggregate: false`; in review. See section 7 for the decisions taken and the exit file. (v0.2, 2026-12-03, was design only.) v0.2 fixes two review findings: nullable unique keys, and independent state quantities sharing one functional key.

**Builds on:** [Memory lifecycle and graph layer](2026-11-14-graph-layer-design.md) v0.5.1 (approved 2026-11-14; phases 0–2 on `main`, retrieval still defaults to `vector`) and [hermes-memory-dev-spec.md](../../hermes-memory-dev-spec.md) Specs 1, 2, 7, and 8. Spec 7 is session task-splitting for `work_item`. Spec 8 is tiered injection. Neither extracts quantities.

**Input, not a finished score.** A read-only pass over an in-progress LongMemEval-S run on v1.0.1 (`pyproject.toml` version `1.0.1`, `main` at `98cd4b5`) reported, on 181 shared answered questions and zero temporal, knowledge-update, or assistant questions in that slice: multi-session misses were about 92% count/sum/arithmetic, and 67% (tiered off) to 80% (tiered on) of misses were incomplete retrieval. Only 3 (off) and 1 (on) misses had every evidence turn and still failed. Those database counts (760 `claims` rows, verbs mostly `is`, no quantity columns, 0 of 230 multi-session evidence turns carrying a claim) were **not** re-queried for this spec. The code claims below were.

## 1. Problem

Answer time cannot add, count, or diff what was never stored as a number.

`extract_assertions` (`src/hermes_memory/reception.py`) emits only `<Entity> is|uses <object>` from a user span. The seeded verb table (`sql/migrations/V18__claims_evidence.sql`) has no quantity verb. `claims` has `valid_from` / `valid_to` and a literal `object_canon`. It has no count, amount, unit, currency, or event-date column. Evidence such as "rode Space Mountain three times", "70 hours", and "$15" stays in `conversations.content`.

The current-claim unique index collapses repeats:

```sql
CREATE UNIQUE INDEX claims_current_key ON claims (
    owner, subject_id, verb,
    (CASE WHEN object_id IS NOT NULL THEN 'e:' || object_id::text ELSE 'l:' || object_canon END),
    polarity)
  WHERE status IN ('grounded', 'unconfirmed') AND valid_to IS NULL;
```

Two different $15 spends that normalize to the same literal become one current row. A later `SUM` over `claims` is then wrong. `seen_count` is frozen (graph-layer spec §4.2) and is not a quantity.

`retrieve_hybrid` (`src/hermes_memory/retrieve_hybrid.py`) and `claim_walk.walk` fuse and walk claim ids. They do not `COUNT` or `SUM`. The served prefetch path does not call them unless `retrieval_mode == "hybrid"` (`provider.py` around the hybrid gate). The default is `vector` (`config.py`, `retrieval_mode: str = "vector"`).

The served path embeds the query, searches `vector_k` (default 12), drops hits under `min_similarity` (code default 0.58; the in-progress run's user config used 0.55, which is not the code default), hard-sets `paths = []`, packs ±1 neighbors, and renders with `format_span_injection` inside `injection_token_cap` (`int(min(max_tokens, 1200) * 0.90)` = 1080 when `max_tokens` is 1200). The answer model is then asked to do the arithmetic over whatever excerpts fit. When the excerpts are complete it usually can (the 3 and 1 complete-evidence misses). When they are not, it cannot. Aggregation has to be a query, and the numbers have to be stored before that query runs.

## 2. Principles

1. **Compute-aware memory.** Spend a model call only where and when a question needs it. Deterministic extractors run at write time. Retrieval stays cheap and wide. A model runs at query time only for a question type the rules could not answer, and the typed rows are cached so the next ask pays nothing. A general LLM is not the default extractor for quantities.
2. **`claims` stays the semantic authority for what is true now.** State facts (a salary, a city, a role) keep the v0.5.1 timeline: functional verb, event-time intervals, `valid_to IS NULL` meaning current. Owner is `conversations.agent_identity` on every key. Evidence rebuilds the timeline in the same transaction.
3. **An additive event is not a current interval.** Count and sum questions need one row per event. Folding those events into `claims_current_key` destroys the sum. The event row is a span projection, deleted with the span, not a second store of "what is true now."
4. **No raw turn text in shadow or eval logs.** A quantity row holds typed fields, a bounded summary, and a hash of the matched slice. `retrieval_shadow` (`V20`) already stores a 16-byte HMAC query key, ids, and latencies.
5. **The prompt path stays relational and inside the existing budget when it does not call a model.** Graph-layer decision: prefetch p95 ≤ 300 ms at 10k turns, AGE not on that path. The aggregation SQL arm fits in that budget. A query-time model arm is a separate budget (see §4.4) and is off unless the question type asks for it.
6. **Tests first. Migrations take the next free `V<N>` at merge.** As of 2026-12-03, `sql/migrations/` stops at `V24` (V4 and V5 were never used). This spec writes `V<N>` for the next integer after the highest file present when it merges. Idempotent (`IF NOT EXISTS`, guarded `DO` blocks).
7. **Abstain rather than invent.** A rule that cannot name the item and a number, duration, money amount, or date writes nothing. The turn stays findable by vector search.

### Where this diverges from v0.5.1, and why

- **v0.5.1 §5.2 runs a model tier on every substantive turn** (`llama3.2:3b` in the spec; `extract_mode` on `main` defaults to `rules_only`). Turning that tier on to catch "$15" would spend an LLM call on every stored turn, including turns no question will ever aggregate. Compute-aware memory leaves that tier off for this feature. Quantities come from rules at write time. A model, if one is ever used, runs once over the retrieved candidates of an aggregation question and caches (the retrieval spec and the Phase 2 notes). That is a deliberate change to decision 2's *placement* of model work: still never on the default prompt, and no longer once per turn.
- **v0.5.1 says nothing but `claims` holds facts.** Additive events cannot live only as current claims without collapsing. `quantity_span` is justified in §3.2. State quantities stay on `claims`.
- **No AGE quantity nodes.** Decision 6 stands. There is no Cypher consumer for a sum. `GROUP BY` is SQL.

## 3. Design

### 3.1 What a quantity is

Two kinds. The extractor must pick one and abstain when it cannot.

| Kind | Example | Identity | Who wins |
|---|---|---|---|
| `event` | "rode Space Mountain three times", "$15 on coffee", "70 hours" | one row per mention that is a distinct event | rows add; a retract drops rows from that span |
| `state` | "my budget is $400", later "my budget is $500" | functional claim on `(owner, subject_id, verb, attribute)` | the event-time timeline for that attribute; latest open interval is current. A different attribute (salary vs budget) is a different key |

Fields on an event row, all nullable except identity and kind:

- `item_canon` — normalized item or activity ("space mountain", "coffee"). Empty item abstains.
- `count_value` — numeric (`3`, or `1` when the text counts one occurrence).
- `amount` — numeric, signed only when the text has an explicit minus.
- `unit` — `hour`, `minute`, `day`, `usd`, or a small closed list. Unknown unit abstains the unit and keeps the number only when the pattern was a bare count.
- `currency` — ISO-like code when the pattern was money (`USD`). A bare `$` maps to `USD` only inside this rules version, and the version is pinned so a later change re-extracts.
- `event_date` — the date the text is *about*, when a date or a resolvable relative date is in the same sentence. Null when it is not. This is not `claims.valid_from`. `valid_from` is when the user said it (`conversations.ts`).
- `session_id` — copied from the span.
- `summary` — at most 160 characters, the matched slice after the existing secret redaction, not the whole turn.
- `slice_hash` — SHA-256 of the matched slice. Logs and shadow rows store the hash and the typed numbers, not `summary`, when they are shadow tables.

`event_date` resolution that needs the session's calendar ( "yesterday" ) uses `conversations.ts` of that span as the anchor. If the anchor is missing, the date stays null and the number is still stored.

### 3.2 Storage

**State quantities extend `claims`.** Add nullable `amount`, `unit`, `currency` on `claims`. The object stays a literal in `object_canon` (v0.5.1 §4.2). New functional verbs, added only by migration, with phrases in `verb`:

- `amount_is` — functional. "my budget is $500" supersedes "my budget is $400", and does not supersede "my salary is $5000".
- `count_is` — functional, for a stock ("I have 3 bikes"), which is a latest-value question, not a sum. "3 bikes" does not supersede "2 cars".

`store_claims.timeline_key` (`src/hermes_memory/store_claims.py`) drops the object for every functional verb:

```python
TimelineKey(owner, subject_id, verb, None if verb_rec["functional"] else object_key)
```

A single `amount_is` on the `self` entity is therefore one timeline. The second state quantity closes the first interval. The measured attribute has to be inside the key `timeline_key` already keeps.

**Attribute in the key.** The subject of a state quantity is an entity for the attribute, not `self`. "my budget is $400" is subject `budget`, verb `amount_is`, object literal `400`. "my salary is $5000" is subject `salary`, same verb, object literal `5000`. Those are two `subject_id`s, so two functional keys, and both stay current. The same rule applies to `count_is`: the counted noun is the subject ("bikes", "cars"). `self` remains the subject of `lives_in` and the other functional verbs that are not amounts or stocks. `lives_in` is unchanged: NYC then Austin is still one key.

The amount and unit columns are a typed copy of the literal so SQL does not parse `object_canon`. They are not the key. The current-key expression stays `(owner, subject_id, verb, object identity, polarity)` as v0.5.1 wrote it. What changes is which `subject_id` the rules pass in.

If the rules cannot mint an attribute entity, the fallback is a code change in `timeline_key` only for `amount_is` and `count_is`: the fourth component is a non-null `attribute_canon` (`budget`, `salary`, `bikes`) instead of `None`. Every other functional verb still passes `None`. That fallback is a change to the function above and needs the NYC → Austin test to stay one key. The attribute-entity path is the one to implement first, because it does not fork `timeline_key`.

**Event quantities go in a new table `quantity_span`.** It is not a claim and it is not inserted into the current-key index.

```text
quantity_span(
  owner, id,
  span_id, session_id,
  kind,                  -- 'event' only in this table
  item_canon,
  count_value NUMERIC, amount NUMERIC, unit, currency,
  event_date DATE,
  summary, slice_hash,
  extractor, extractor_version,
  event_time,            -- conversations.ts of the span
  state                  -- live | withdrawn
)
  PRIMARY KEY (owner, id)
  FOREIGN KEY (owner, span_id) REFERENCES conversations(agent_identity, id) ON DELETE CASCADE
```

The idempotency index includes nullable measure columns (`amount`, `currency`, and often `event_date` and `count_value`). A Postgres `UNIQUE` index treats NULLs as distinct, so a retry of the same span inserts a second live row and a later `SUM` double-counts.

The image is PostgreSQL 17. `docker/Dockerfile` pins `apache/age:release_PG17_1.6.0`. `NULLS NOT DISTINCT` has existed since PostgreSQL 15, so this image has it. The partial unique index is:

```sql
CREATE UNIQUE INDEX uq_quantity_span_event ON quantity_span (
    owner, span_id, extractor, extractor_version, item_canon,
    count_value, amount, unit, currency, event_date)
  NULLS NOT DISTINCT
  WHERE state = 'live';
```

A second insert of the same span with `amount`, `currency`, and `event_date` all NULL hits that index and does not add a row. Do not use a plain `UNIQUE` constraint here. If a future image is older than PostgreSQL 15, replace the index with a non-null `event_identity` column, the SHA-256 of the normalized fields with a fixed token for each NULL, and put that column in the key instead. This repo's image does not need that fallback.

Span delete cascades. Owner cannot point at another owner's span, because the foreign key is the same composite the graph-layer spec required for `claim_evidence`.

Writers run inside the rules publish transaction, after the fence check (`store_jobs.job_fence_check`). A failed statement rolls back the quantity rows with the claim evidence. There is no second commit.

**Why not AGE.** Aggregation is a bounded SQL aggregate over one owner's rows. The graph-layer spec keeps AGE for the Session/Turn flower and the code-ingest File/Imports graph, and refuses a claims projection without a Cypher consumer. A sum has no such consumer. Putting numbers on `:Turn` properties would also hide them from the index the prefetch query needs.

**Why not only `claim_evidence` columns.** Evidence rows must reference a claim and a timeline key. An event that is not an SVO fact would require a fake claim per coffee purchase, and the unique index would then collapse two purchases that share a literal. The event table avoids that. A state fact still gets `claim_evidence` exactly as today.

### 3.3 Write-time extraction

Rules only, on the existing `extract_rules` job. No new model job. `extract_mode` stays `rules_only`.

The function is pure, same style as `extract_assertions`: no I/O. It sees only `segment_turn` segments of kind `authored`. Pasted email, logs, and code fences stay out (dev spec Spec 1: pasted text is not user-grounded). Code-looking lines already screened by `should_enqueue_model` are not the input of this rules pass either.

Patterns, high precision, versioned by `RULES_VERSION`:

- Money: `$` or `USD` plus a number, with an item from the same sentence when one is present.
- Counts: a number or a small word-number (`one` through `twelve`) plus `times` / `x` beside an item. "three times" stores `count_value = 3`, not three rows.
- Durations: a number plus `hour(s)`, `minute(s)`, `day(s)`.
- Explicit dates in the same sentence: ISO dates and `Month D, YYYY`. Relative dates only with the span timestamp anchor above.

Anything softer ("a couple", "about seventy", "the expensive one") abstains. Those residuals are the only text a later query-time model is allowed to see, and only when a question asks for an aggregate the rows do not cover (§3.5).

A state sentence ("my budget is $400") attaches to the attribute entity from §3.2, not to `self`. Event rows do not require an entity. They are about the item and the number.

Assistant turns do not produce live event rows. That matches "only `speaker='user'` evidence can ground a claim." A later spec can add unconfirmed assistant quantities. This one does not.

Batching: the rules job is already one span per job and session-ordered (`extract_rules`, lease 60 s in the graph-layer spec). Model batching (`MODEL_BATCH_SIZE = 8` in `store_jobs.py`, flushed on session end) is unchanged and stays unused while `extract_mode` is `rules_only`. Do not batch quantity rules through the model window.

### 3.4 Answer-time aggregate

A deterministic router runs in prefetch before the packer. It is a keyword classifier, not a model. Phase 2 may replace it with a tiny head; until that head beats the keywords on the eval set, the keywords stay.

| Route | Cues (start here, tune only by the ablation) | Query |
|---|---|---|
| `count` | how many, number of, how often | `COUNT` or `SUM(count_value)` over live event rows for the item |
| `sum` | total, how much, how long, in all | `SUM(amount)` or `SUM` of a duration normalized to one unit |
| `date_diff` | how many days between, how long after | two `event_date`s, or a state `valid_from` pair, difference in days |
| `latest` | now, currently, latest, these days | current functional claim (`valid_to IS NULL`) for that attribute's subject and verb |
| `lookup` | anything else | today's vector path, no aggregate |

The SQL is owner-scoped, parameterized, and limited to live rows. It does not scan another owner. Item match is normalized equality plus `pg_trgm` only when the question's item and the stored `item_canon` share a token. A miss returns an empty aggregate, which the renderer reports as "no stored quantity", and the vector excerpts still attach so the model can abstain in prose. The renderer does not invent a zero.

Injected block, inside the existing token cap, ahead of the excerpts, carved from the supporting-turn budget the way the facts block already is (dev spec: new blocks never grow the 1080 cap):

```text
<aggregate op="sum" item="space mountain" value="3" unit="count" rows="1" spans="101,102"/>
```

Span ids are included so a citation can be checked. The aggregate line's tokens count toward `injection_token_cap`. If it does not fit, the excerpts shrink, the aggregate stays.

**Latency budget.** The aggregate statement's p95 target is ≤ 40 ms at the LongMemEval-scale corpus and ≤ 40 ms at the graph-layer 10k-turn gate. It runs only on `count` / `sum` / `date_diff` / `latest`. `lookup` does not pay it. The rest of prefetch keeps the v0.5.1 p95 ≤ 300 ms at 10k turns. Index: `(owner, item_canon, state)` and `(owner, event_date)` where `state = 'live'`.

`date_diff` across a knowledge update reads `claims.valid_from` / `valid_to` for a functional verb, which is the existing timeline, not a new clock. Do not describe that as bi-temporal. Transaction time is not stored (see `docs/CORRECTIONS.md` #7).

### 3.5 What this spec does not do at query time

If the route is an aggregate and the SQL returns no rows, prefetch does **not** call a model. It injects the empty aggregate and the vector excerpts. Query-time extraction over candidate turns, cached back into `quantity_span`, is specified as an ablation condition in the retrieval-widening spec and as a Phase 2 model option. It is not the default path of this spec. That keeps decision 2's latency promise on the default path.

## 4. Migration and rollout

1. Tests listed in §5 land first and fail on current `main`.
2. `V<N>__quantity_span.sql` creates the table, the partial unique index, the lookup indexes, the nullable `claims` measure columns, and the two verbs. Idempotent. No rewrite of existing claim rows except the optional literal parse, which is a `DO` block guarded by a `data_migrations` key so it runs once.
3. Rules version bumps in the shared constant the dev spec calls `RULES_VERSION`. Old evidence is not deleted. New event rows appear only for spans extracted with the new version. Re-extraction of an old span supersedes that span's older rules rows (`state = withdrawn`) in the same transaction, per v0.5.1 §5.2.5, and writes a diff count (rows added, rows withdrawn) with no turn text.
4. Default `retrieval_mode` stays `vector`. Default `extract_mode` stays `rules_only`. The router and the SQL arm ship on for the four aggregate routes because they are empty until rules have written rows, and an empty aggregate plus today's excerpts is the current behavior plus one labeled line.
5. Rollback: a config flag `quantity_aggregate: false` skips the router and the SQL and restores today's prefetch bytes. The table can stay. Dropping it is a later migration, not the rollback.
6. Installed database `:5452` is not migrated by this design. A backfill there is a write under the dev spec's backup-and-ask rule. Eval uses a throwaway `*_eval` database only (retrieval spec).

## 5. Test plan

Pure tests, no database:

- "rode Space Mountain three times" → one event, `count_value = 3`, item canon `space mountain`.
- "$15" and "$15" in two sentences with different items → two rows.
- "my budget is $400" then a later span "my budget is $500" → one functional timeline for `budget`, current amount 500, previous interval closed. This is a store test, beside the existing NYC → Austin → NYC case.
- "my budget is $400" and "my salary is $5000", in either order, leave both claims current (`valid_to IS NULL`). Salary does not close budget. Same for `count_is`: "3 bikes" and "2 cars" are both current. `lives_in` NYC then Austin is still one key.
- A pasted log line `Worker uses 4GB` inside a fence → no `quantity_span` row.
- "a couple of times" → no row.
- A secret-shaped token in the matched slice is redacted in `summary` and absent from `slice_hash`'s preimage log (hash the redacted slice).

Database tests (`tests/integration/`, `--migrate` on a `*_eval` or `hermes_test` DSN, the pattern the dev spec already uses):

- Retrying the rules job does not duplicate `quantity_span`. The retry case that must fail closed is a row whose `amount`, `currency`, and `event_date` are NULL (a bare count). A second publish of that same span, extractor, and version inserts zero new live rows, and `SUM(count_value)` does not double. This is the `NULLS NOT DISTINCT` test. A unique index without that clause fails it.
- Deleting the span cascades the rows.
- Owner B with the same session id and the same sentence is invisible to owner A's `SUM`.
- `SUM(count_value)` over three event rows is 3, while a claim unique-key collapse of the same literals would have been 1. The test asserts the sum, which is the bug this table exists to prevent.
- Prefetch of "how many times did I ride Space Mountain" includes `<aggregate ... value="3"` and the span ids, and the block's token count is ≤ `injection_token_cap(1200)`.
- A `lookup` question issues no aggregate statement (assert the store method was not called).
- p95 of the aggregate statement over a seeded 10k-turn owner is reported; the gate is ≤ 40 ms. If the machine cannot seed 10k, the test skips with a reason and the eval harness reports it later. Do not fake the number.

Eval, after the retrieval spec's harness exists: on the already-ingested LongMemEval `*_eval` database, answer-only, report count/sum/date-diff/latest accuracy before and after the rules backfill of that eval database. The backfill is a write to an eval database, allowed. It is not a write to `:5450` or `:5452`. No `--reuse-dsn`.

## 6. Open questions

1. Is `USD` the right default for a bare `$` in this corpus, or should bare `$` abstain the currency and keep the amount?
2. Should "three times" in one sentence be one row with `count_value = 3` (this draft) or three event rows? Sums match either way; session counts do not.
3. The in-progress run had no temporal or knowledge-update questions in the 181. `date_diff` and `latest` are specified from the benchmark's question types, not from that slice. Confirm they should ship in the same migration as `count`/`sum`.
4. May a query-time model later write `quantity_span` rows with `extractor = 'query_model'`? This draft allows the column values and leaves the caller to the retrieval spec. Owner decision: yes only with a coverage stamp (which span ids were scanned), so a partial sum is not later treated as complete.
5. Word-numbers stop at twelve in this draft. Confirm that list against the eval corpus before widening it.

## 7. Sprint 4 implementation decisions (v0.3)

These are the answers the build took. Each can be overridden in review.

1. Open question 1: a bare `$` is `USD`.
2. Open question 2: "once", "twice", "thrice" and "N times" in one sentence make one row with `count_value` N.
3. Open question 3: `date_diff` and `latest` ship in V26 with `count` and `sum`.
4. Open question 5: word numbers stay one to twelve.
5. The rollback flag is also the rollout flag. `quantity_aggregate` defaults **off** and gates both the rules write and the prefetch read, because the judged run has not happened (ROADMAP item 5). Section 4 item 4's "ships on" is not adopted yet.
6. The quantity rules have their own version, `QUANTITY_RULES_VERSION = "1"`, with extractor `rules_quantity`. The claim `RULES_VERSION` is unchanged, so claim evidence and supersession do not churn. State quantities still go through the rules claim path.
7. The unique event key adds `slice_start`, so two identical mentions in one turn stay two rows.
8. Item match is token overlap with naive singular/plural, not `pg_trgm`.
9. `week` is in the unit list.
10. Router precision tuning from the first 500 pass (section 3.4 allows tuning by the ablation): comparisons, savings, discounts, unit prices, rates, "ago", "most recent", month and year units, and distinct-thing counts go to lookup. `count` needs "how many times". "How long" needs a total cue and reports in the largest stored unit. `date_diff` needs "between A and B".
11. Known limits after the review fixes: distinct-thing counts ("how many plants") and implicit single events ("I rode the Xcelerator on October 8th" as one ride) are out of reach for rules. Running totals apply to every matched row of a unit, so two different things stated as running totals in one question collapse to the latest. Bounds ("over $1,000") still abstain.
12. Review fix, double counting: `quantity_span.mention` is `event`, `recap` or `running_total`. At aggregate time the latest running total of a unit replaces earlier rows of that unit, and a recap or a same-explicit-date mention with the same unit, value and item collapses into the kept event. Two plain undated mentions stay two events.
13. Review fix, principle 7 narrowed: approximations ("around 70 hours", "about $200") are stored as the stated number. Bounds and vague words ("a couple", "about seventy") still abstain.
14. Review fix, `date_diff` reads the two named events' own turns: each event phrase is embedded, the owner-scoped nearest user turns (top 12) are scored by shared event tokens, and the date is a date phrase in the naming sentence or the turn timestamp. No quantity row is needed.
15. Review fix, item match: an item token, or two summary tokens, shared with the question.

16. After the judged run: `quantity_aggregate_routes` (default `["date_diff"]`) limits which routes inject when `quantity_aggregate` is on. count, sum and latest are kept but do not inject until they are listed.

17. Sprint 4b, abstain over a wrong total: a count or sum injects nothing when a named item ("A and B", "A, B and C") has no matching row, or when a total over several things ("in total", "combined", "across all") rests on one row. A count, sum or latest miss injects nothing, so its prefetch bytes equal flag off. A date_diff miss keeps the `no stored quantity` line.
18. Sprint 4b, item match (replaces decision 15 for count and sum): a row names an item when its item words or summary hold two of that item's words, or one for a one-word item. A trailing "for X" or "at X" phrase in the question is context and never matches on its own. Tried and rejected: a past-tense and -ing lemma ("raised" for "raise"). On the eval it added two wrong totals and no exact match.
19. Sprint 4b, dedupe: running totals are ordered by the stated date, then the session time. An event with the same value and item as the kept running total collapses into it. "last time" is a recap cue.
20. Sprint 4b, rules v2 (`QUANTITY_RULES_VERSION = "2"`, event rows only; state claims keep the v1 rules so claims do not churn): "used to", "each time", "every time", "can" and "could" in the number's clause make a habit or a plan, not an event. "in the last N weeks" and "over the past N days" are windows, not durations.
21. Sprint 4b, router: "exceed" questions are lookup, and "number of days, hours, minutes or weeks" is a duration sum.
22. Sprint 4b, routes: `quantity_aggregate_routes` also accepts `sum_money` and `sum_duration`. The default stays `["date_diff"]` until a judged run shows no question type dropping. Exit file: [`2026-12-12-sprint4b-quantity-exit.json`](../../../docs/evals/longmemeval/500_run/artifacts/committed/2026-12-12-sprint4b-quantity-exit.json).

Exit file: [`docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json`](../../../docs/evals/longmemeval/500_run/artifacts/committed/2026-12-11-sprint4-quantity-exit.json).

## Changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 0.1 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | Design only. Event rows in `quantity_span`, state quantities on `claims`, rules at write time, SQL aggregate in prefetch. Compute-aware: no per-turn model call. |
| 0.2 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | Review: `NULLS NOT DISTINCT` on the event unique index (Postgres 17 image). State quantities key by attribute subject so budget and salary stay current together. Retry test covers NULL measures. |
| 0.6 | 2026-12-03 | 2026-12-12 | Grok Bot (Sprint 4b) | Decisions 17-22: abstain over a wrong total, item and context match, dedupe, rules v2, per-kind sum routes. |
| 0.5 | 2026-12-03 | 2026-12-11 | Grok Bot (Sprint 4) | Decision 16: only date_diff injects by default (quantity_aggregate_routes). |
| 0.4 | 2026-12-03 | 2026-12-11 | Grok Bot (Sprint 4) | Review fixes: decisions 11-15 (restatements and running totals, approximations, turn-dated date_diff, summary match). |
| 0.3 | 2026-12-03 | 2026-12-11 | Grok Bot (Sprint 4) | Implemented behind `quantity_aggregate: false` (V26). Section 7 lists the decisions and the exit file. |
