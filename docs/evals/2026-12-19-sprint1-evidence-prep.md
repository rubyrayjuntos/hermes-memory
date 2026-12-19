# Sprint 1 evidence prep — Deliverables #258 (D-MVP-8) and #259 (OC-MVP-3)

Prepared 2026-12-19 from main `40a0068`. Analysis only: no code changed, no
external DB touched, no live run performed. Sprint 1: 2026-12-19 to
2027-01-02. Criteria issues: #302 (D-MVP-8), #303 (OC-MVP-3).

## 1. Extraction (#258 / Task #263 live run)

### Configuration surface (`src/hermes_librarian/config.py`)

| Setting | Default | Notes |
|---|---|---|
| `extract_mode` | `rules_only` | Only `rules_only` or `rules_then_model`; anything else is a config error (line 329). Model extraction is opt-in. |
| `extract_url` | empty | OpenAI-compatible endpoint; from env var named by `extract_url_env` or profile config. |
| `extract_model` | empty | From `HERMES_LIBRARIAN_EXTRACT_MODEL` or profile config. Record model + batch size in evidence (#107 constraint). |
| `extract_key_env` | env-name pointer | API key is read from the named environment variable, never stored in config/evidence. |
| `extract_model_schema` | `json_object` | Or `json_schema`. |
| `extract_timeout_s` | 60 | Per model call. |
| `extract_assistant_replies` | `False` | Off by default; enabling changes which spans reach the model. Keep off for the #263 run unless maintainer decides otherwise. |

Activation rule (`provider.py`, `graph_runtime.py`): model extraction runs
only when `extract_mode == rules_then_model` **and** both `extract_url` and
`extract_model` are set. Otherwise pending model jobs stay queued and health
says why.

### Batch triggers (`src/hermes_librarian/store_jobs.py`)

- `MODEL_BATCH_SIZE = 8` eligible, non-duplicate user turns per batch.
- `MODEL_BATCH_IDLE_S = 600` — 10-minute idle flush.
- `MODEL_BATCH_MAX_WAIT_S = 1800` — 30-minute max wait.
- Session-close flush in `provider.py` (failure falls back to idle flush).
- Rule extraction remains per-turn and independently ordered; the model
  batch is the fallback layer, not a replacement.
- Durable job lifecycle: lease-and-fence, `JOB_MAX_ATTEMPTS = 5`, backoff
  5/30/120/600s. Append-to-latest-pending batching; a batch at size cap or
  already leased is not appended to.

### Health: pending + usage accounting (`graph_runtime.py` stats)

`model_extraction` block reports: `mode`, `configured`, `model` (only when
configured), `disabled_reason` (`rules_only mode` or
`configure extract_url and extract_model`), `batch_size`,
`idle_flush_seconds`, `max_wait_seconds`,
`pending_while_disabled` (pending + retryable `extract_model` jobs while
not configured; 0 when configured), and `usage` from
`store.model_extraction_usage()` (durable model calls / token usage;
`None` with a logged warning if unavailable — evidence must record which).

This directly covers Task #265's disabled-mode verification: run with
`rules_only`, confirm `pending_while_disabled` counts queued jobs, zero
model calls, default unchanged.

### Existing tests

- `tests/test_model_extract.py` (6 tests), `tests/test_extraction_jobs.py`
  (16), `tests/test_extraction_worker.py` (10),
  `tests/test_extract_model_client.py` (5), plus
  `test_enqueue_model_no_cue.py`, `test_extraction_diff.py`.
- Prior eval evidence: `docs/evals/2026-11-18-enqueue-fix-and-model-diagnostics.md`
  and the 2026-11-18 paraphrase/golden JSON runs (llama32-3b, nemotron,
  longcat, step-flash, rules-only baselines). Context only — D-MVP-8
  requires live processing + human inspection at the candidate SHA.

### What the live run (#263) needs from the maintainer

1. **Endpoint decision**: which OpenAI-compatible endpoint + model
   (local vs hosted), and the API key placed in the named env var by the
   maintainer — never in chat, config files, or evidence.
2. **Data authorization**: explicit approval for which real user turns may
   be sent to that endpoint (8 eligible, non-duplicate user turns), or a
   decision to use synthetic/seeded turns instead. This is a data-transfer
   choice, not a technical one.
3. **Target store**: which DB the run writes to (installed `:5452` vs a
   disposable/eval store), with backup expectations stated before writes.
4. **Candidate SHA freeze**: confirm evidence pins to `40a0068` or a later
   chosen SHA; a new candidate re-opens invalidated rows (#302).
5. **Observer/approver**: who inspects published claims (#264) and accepts
   the D-MVP-8 verdict.

### Redacted evidence checklist (#263–#266)

- [ ] Candidate SHA, CI run link, config snapshot (mode, model name,
      batch size 8, schema mode) — no endpoint key, no raw URL credentials
- [ ] Trigger demonstrated: batch-full (8), idle (600s), or session-close,
      named explicitly; duplicate exclusion shown
- [ ] Per-turn rule extraction order preserved, independent of model batch
- [ ] Published claims traced to declared source turn; relationship
      entailment judged by named human; mismatches recorded (#264)
- [ ] Disabled-mode check: `pending_while_disabled`, zero model calls,
      `rules_only` default intact (#265)
- [ ] Usage accounting reconciled: durable calls + tokens vs health block
- [ ] #107 limitation noted: model/batch-size recorded, small-model
      cross-turn hallucination caveat stated in consolidation (#266)
- [ ] No private conversation text beyond authorized, redacted excerpts;
      counts and hashes preferred over verbatim turns
- [ ] Verdict recorded on #302; RELEASE_CRITERIA D-MVP-8 row updated only
      on maintainer acceptance

## 2. OC-MVP-3 (#259): live graph explains a session

### Criterion (RELEASE_CRITERIA.md, Open)

Session with ≥3 turns mentioning ≥2 named entities each, opened in the
pane's live graph view: (a) ≥1 node per mentioned entity labeled from
`noun.label`; (b) ≥1 edge between two of them, hover/click shows real
`magnitude`/`beam_score`; (c) layout is not the Session/Turn flower;
(d) a human can say what the conversation was about from the graph alone.

### Existing evidence — and why none of it closes the row

- RELEASE_CRITERIA records level-5 API proof only: Nightingale session on
  installed `:5452` (4 turns, 9 nouns, 7 mentions). Explicitly **not** a
  level-6 graph-view artifact for (a)–(d).
- `docs/reports/2026-09-07-oc-mvp-4-level6.md` (+ `-b`, JSON): level-6 pass
  on the **retired Fountain UI** at `ba2fd9d`, Documents DB `:5450`
  (869 turns / 1902 nouns / 2093 mentions). Hover was partial (synthetic
  pointermove, no visible capture). Does not demonstrate Graph Explorer,
  the active frontend (`ui/graph-explorer`, assets in `docs/graph/explorer`).
- `docs/reports/pane-level6-2026-09-05.md`: OC-MVP-1 honesty artifact.
  Explicitly does not close OC-MVP-3/4.
- `docs/evals/` golden/paraphrase JSON: extraction quality evidence,
  Nightingale appears as a test entity; not session-graph evidence.
- DEFINITION_OF_DONE: user-facing pane work requires **level 6 with
  artifact**. API responses and file-checked claims are level 4–5.

### Keyless Turn vertices (#245) — code path

`provider.py::_link_turn_flower` (line 1283):

- The current turn's vertex is merged with full props: `name=turn_<conv_id>`,
  `session_id`, `turn_id`, content excerpt, `created_at`.
- The **previous** turn, when only `previous_conversation_id` is known, is
  merged as a stub with **only `name=turn_<prev_id>`** — no `session_id`,
  no `turn_id`, no content. That stub is the keyless Turn of #245. If the
  previous turn is later processed normally, merge should enrich it; if it
  never is (e.g. boundary/crash), a keyless vertex persists.
- If `session_id` is empty, no Session vertex, no `IN_SESSION`, and no
  `NEXT` edge are written at all.
- Flower edges (`NEXT`, `IN_SESSION`) are prompt/view organizers only
  (CORRECTIONS #1); retrieval reads Postgres `noun`/`semantic_edge`.

Walkthrough implication: the #259 observer must state whether keyless Turn
vertices are visible in Graph Explorer or affect the session explanation.
If they do, #245 becomes a #262 blocker decision (recorded scope ruling).

### What the level-6 walkthrough (#269–#272) needs

1. **Qualifying session**: ≥3 turns, ≥2 named entities per turn, in the
   store the pane actually reads — maintainer confirms which DB and that
   the session may be shown/recorded. Beware #72: consecutive-pair mentions
   can hide an entity (Atlas example), so pick/seed a session where
   entities genuinely co-occur.
2. **Graph Explorer at candidate SHA**, not Fountain; screenshot/video
   artifact showing (a) entity nodes with `noun.label`, (b) a real scored
   edge with hover/click `magnitude`/`beam_score`, (c) non-flower layout.
3. **Named human observer** who writes, from the graph alone, what the
   conversation was about (d) — before being told. Maintainer acceptance
   recorded on #303.
4. **Keyless-Turn statement**: visible or not, effect on explanation, per
   #245 ruling.
5. Redaction: entity labels and structure are the evidence; verbatim
   private turn text only as authorized.

## Open maintainer inputs (both Deliverables)

Endpoint + model + key placement; data authorization for real turns;
target store for writes; candidate SHA freeze; named observers/approvers
for #264 and the OC-MVP-3 walkthrough; qualifying session selection.
Nothing in this prep authorizes a live run.
