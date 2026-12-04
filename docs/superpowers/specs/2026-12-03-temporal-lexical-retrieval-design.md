# Temporal signal, lexical retrieval, and supersession — design

**Status:** draft v0.1, 2026-12-03. Design only. Not approved.

**Builds on:** graph-layer spec v0.5.1 §4.2 (event-time timelines, functional verbs, `valid_from` / `valid_to`) and §6 (RRF k=60, MMR λ=0.7, no lexical arm, no recency term). `docs/CORRECTIONS.md` #7 (this store is not bi-temporal) and #8 (the old three-term `recency_score` mixer is deleted; `test_score_contract.py` fails CI on a new three-term weighted sum outside `walk.py` / `store.py`).

## 1. Problem

`retrieve_hybrid` builds three rankings — claim-vector hits, claims that share a retrieved turn, and the two-hop walk — and fuses them with RRF. MMR then diversifies by cosine of `fact_vec`. Nothing in that function reads a `tsvector`, a recency rank, or `valid_to`. `event_time` is copied onto the fact as the max of its supporting turns and is not a sort key.

The served path does not call `retrieve_hybrid` unless `retrieval_mode == "hybrid"`, and the default is `vector`. A lexical index that exists only inside `retrieve_hybrid` would not have changed the in-progress LongMemEval run. Both of that run's conditions took the vector branch.

Lexical match is the cheap channel for the strings vector similarity drops: a proper name, "$15", "70 hours". Those are exact tokens. Cosine over a 768-d embedding is the wrong tool for them, and it is the only tool the default path has. The graph-layer spec's own read path already splits the query into grams for entity linking, and that linking is also behind the hybrid flag.

Knowledge-update questions need the opposite of a wider bag of turns. They need the current interval and the interval it replaced. The timeline rebuild already computes that for functional verbs. The hybrid renderer does not show the replaced value as replaced. The in-progress 181-question slice contained zero knowledge-update questions, so this section is specified from the benchmark's question type and from v0.5.1, not from that slice's misses.

## 2. Principles

1. **Compute-aware memory.** A `tsvector` lookup and an `ORDER BY ts` are free at query time. They do not call a model. Supersession is the timeline rebuild that already runs at write time, not a new LLM comparison per question. An NLI model for contradictions is Phase 2 and stays off this path until it beats the timeline on a labeled slice.
2. **Recency is its own ranking, not a revived weighted sum.** RRF can take another list. A new `0.5 * sim + 0.3 * recency + 0.2 * graph` term would trip the score-contract test and would restore a scorer `CORRECTIONS.md` #8 deleted.
3. **One clock.** Order and validity use the turn's capture time (`conversations.ts`), which the timeline already stores as `valid_from` / `valid_to`. Transaction time is not added. Do not call the result bi-temporal.
4. **The default served path stays vector until the ablation says otherwise.** Lexical and recency ship behind flags defaulting off, measurable as arms of the retrieval-widening spec. Hybrid remains opt-in.
5. **Owner on every lookup.** The lexical query and the recency ordering filter `agent_identity` the same way `vector_search` does.
6. **Tests first. Next free `V<N>` at merge** (highest file on 2026-12-03 is `V24`).

### Where this diverges, and why

- **v0.5.1 §6 puts every new arm behind `retrieval_mode=hybrid`.** This spec adds a lexical flag on the vector path as well, because that is the path the eval actually serves. The flag defaults off, so the default bytes do not change. The divergence is the flag's location, not a silent default flip.
- **Postgres full text is not Okapi BM25.** `ts_rank_cd` is the implementation. Calling it BM25 would be false. A BM25 extension (a different index, a different dependency) is out of scope until `ts_rank_cd` has been measured on the eval database and lost.
- **Supersession stays on `claims`, not on AGE.** The flower has no validity intervals. Decision 6 stands.

## 3. Design

### 3.1 Lexical channel

A generated column on `conversations`:

```text
content_tsv tsvector
  GENERATED ALWAYS AS (to_tsvector('english', coalesce(content, ''))) STORED
```

and a GIN index on `(agent_identity, content_tsv)`. If a generated column plus an expression index is awkward under the installed Postgres, the migration stores `content_tsv` and fills it in the same write transaction that inserts the turn. The implementer picks the one `EXPLAIN` shows using the index. Both are idempotent.

Query: `plainto_tsquery('english', $query)` AND `agent_identity = $owner` AND `content_tsv @@ query`, ordered by `ts_rank_cd`, `LIMIT` the same k as the vector arm. Secrets: a turn whose content matches `SECRET_RE` is already dropped on the vector path; the lexical arm uses the same filter after the fetch, not inside the tsquery.

Ranking id: `conv_<id>`, the same id space as vector seeds, so RRF can mix them.

**Where it plugs in.**

- `retrieval_mode=hybrid`: the lexical id list is a fourth RRF input in `retrieve_hybrid`, beside claim hits, turn-linked claims, and the walk. MMR is unchanged. Lexical-only hits that are turns, not claims, are passed through as extra seeds into the packer. They do not need a `fact_vec`.
- `retrieval_mode=vector` and `lexical_arm=true`: prefetch RRF-fuses the vector seeds with the lexical hits (k=60, the same constant) and then runs today's packer. `lexical_arm` defaults `false`.
- `lexical_arm=false`: today's bytes.

`min_similarity` does not apply to lexical hits. A lexical hit has no cosine. The packer still stops at the token cap, so a lexical flood cannot exceed 1080 tokens. Tiered mode, when on, sends the overflow to pointers (Spec 8) rather than dropping it silently.

Stopword behavior is whatever the `english` configuration does. Entity names and numbers remain. That is the point of the channel. Do not add a custom dictionary in the first migration.

### 3.2 Recency as a ranking

Among the candidates already retrieved (vector, lexical, and, in hybrid mode, claim hits), build one more list sorted by `conversations.ts` descending, and pass it to RRF. Do not multiply scores. Do not read `decay_half_life_days` into this list. That half-life remains the graph-expansion parameter it already is (`config.py` description: recency decay used in graph expansion scoring). The deleted `recency_score` mixer stays deleted.

A knowledge-update or `latest` route (typed-fact spec) does not use this list as its answer. It uses the timeline. Recency-RRF is for ordinary lookup, where a newer phrasing of the same topic should be able to outrank a near-duplicate from a year ago without erasing the older row.

### 3.3 Supersession for knowledge-update questions

The write path is the v0.5.1 rebuild. This spec adds a read.

For a question the router marks `latest` or that the benchmark labels `knowledge-update`:

- Select the current grounded claim (`status = 'grounded' AND valid_to IS NULL`) for the matched functional key.
- Select the immediately previous interval of that same key (`valid_to` equal to the current `valid_from`, or the latest closed interval).
- Render both, labeled:

```text
<fact status="current" valid_from="..." >...</fact>
<fact status="previous" valid_from="..." valid_to="..." >...</fact>
```

The previous value is in the block on purpose, marked previous, so the answer can say what changed. It is not mixed into the unlabelled excerpt pile, which is how a model reports the superseded city.

Non-functional keys change polarity rather than object (v0.5.1 §4.2). The same renderer applies: current polarity, and the previous polarity interval if one exists.

If the rules never extracted the fact, there is no interval to show. The lexical arm can still surface the two turns. The query-time extraction arm in the retrieval spec is what fills the interval later, once, and caches it. This spec does not call a model to decide which claim wins. The timeline already decided, from user evidence and event time. Assistant evidence stays `unconfirmed` and is not the current value (dev spec invariant).

Contradictions the rules did not structure ("I moved" with no city) abstain, as v0.5.1 already requires. Phase 2's NLI model is the candidate for that residue. It is not on this path.

### 3.4 Latency

Lexical lookup p95 ≤ 30 ms and recency sort p95 ≤ 5 ms at 10k turns for one owner, inside the v0.5.1 fusion budget (fusion + MMR + packing ≤ 15 ms, so the sort has to be cheap; 5 ms is the target, **[measure, do not tune the SQL to hit a number that was not measured]**). If the GIN probe is slower than 30 ms p95 on the eval database, the arm stays flagged off and the report says so. It does not ship as a default.

The timeline read is a point lookup on `idx_claims_timeline` (`owner, subject_id, verb`), which V18 already creates. Target ≤ 15 ms p95. It runs only on `latest` / knowledge-update routes.

## 4. Migration and rollout

`V<N>__content_tsv.sql`:

- add the tsvector column (generated or maintained, §3.1)
- GIN index, created concurrently if the migration runner allows it; if it does not, a plain `CREATE INDEX IF NOT EXISTS` inside the migration transaction, which is the pattern the other migrations use
- no backfill of claims
- existing rows get a tsvector from their content as part of adding a stored generated column (Postgres fills it). Confirm that against the installed major version in the migration's comment. If the installed version cannot add a stored generated column without a rewrite that locks longer than the eval database can tolerate, use a batched `UPDATE` by id range in a script that refuses non-`*_eval` DSNs, and leave `:5452` for an owner-approved window.

Flags: `lexical_arm: false`, `recency_rrf: false`. `retrieval_mode` unchanged. Rollback is setting the flags false. The column can stay.

The widening harness gains two arms: lexical on, and recency-RRF on, one factor each, from the recorded baseline. Knowledge-update accuracy is reported only for questions the benchmark labels that way. If the exported slice contains zero such questions, the cell is "not in this export", not a score.

## 5. Test plan

Pure:

- RRF with a fourth list still returns each id once, higher when it appears in more lists (`fusion.rrf`).
- A fixture that would be a three-term weighted sum is not added. The existing score-contract test stays green without a new exemption.

Database:

- Owner A's turn containing "Space Mountain" is a lexical hit for owner A and not for owner B, same session id.
- A turn under `min_similarity` with an exact rare token is returned when `lexical_arm` is on and absent when it is off.
- Token count of the block stays ≤ the cap at k=48 of lexical hits.
- Functional claims NYC then Austin: a `latest` render contains Austin as current and NYC as previous, with `valid_to` on the previous line only.
- A retracted current value does not render as current.
- Cross-owner: owner B's identical "I live in Austin" does not appear in owner A's previous/current block.

No test stores the query string in `retrieval_shadow`. The existing 16-byte `query_key` check stays.

## 6. Open questions

1. Is `english` the right text search configuration for this corpus, or do names get stemmed in a way that hurts (`mountain` / `mountains` is desirable; a name stem is not)? The first measurement uses `english`. A `simple` configuration is a later arm, not a second migration, if the column is generated from a fixed config. Changing the config means a new column. Decide after the first arm's error examples, not before.
2. Should lexical hits bypass `min_similarity` (this draft: yes) even when they are very common words that survived `plainto_tsquery`? If the first arm is noisy, the fix is a minimum `ts_rank_cd`, chosen from that arm's report, not a guess here.
3. The previous-interval renderer assumes the timeline was rebuilt. On a database whose claims are still the pre-V18 shape, the renderer finds nothing and falls through to excerpts. Confirm the LongMemEval eval database's migration head before reading a zero knowledge-update score as a retrieval failure.
4. Phase 2 NLI versus the timeline: the timeline wins when both the old and the new value were extracted. NLI is only for the residue. Confirm that split before anyone wires DeBERTa into prefetch.

## Changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 0.1 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | `tsvector` arm, recency as an RRF list, current-and-previous render for knowledge-update. Flags default off. Not BM25, not bi-temporal. |
