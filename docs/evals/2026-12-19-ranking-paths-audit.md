# Ranking paths audit — Deliverable #261 (Tasks #277–#280)

Date: 2026-12-19. Tree: main `40a0068`. Method: static trace of `src/`,
criteria/docs search. No code edited. Observer: Boone (agent audit);
maintainer acceptance required before any verdict flip.

## #277 — Where/why was reopening D-MVP-4 / RQ-MVP-1 proposed?

**Verdict: no reopening proposal exists in the repo.** Repo-wide search for
`D-MVP-4`, `RQ-MVP-1`, and "reopen" finds only the criteria rows themselves
(`RELEASE_CRITERIA.md:50,93,102,192`) and a spec table mention
(`docs/specs/HERMES_MEMORY_SPEC.md:415`). Both rows read **Met** in a table
whose own header says it is a snapshot at `58e2662` (2026-09-08) and "re-check
a row before treating it as closed" (`RELEASE_CRITERIA.md:3,88`).

The reason a re-check is warranted is visible in-tree: the Met verdict
predates Sprint 5/6 retrieval work that added ranking layers the criteria
text never mentions — lexical arm + recency RRF (`src/hermes_librarian/lexical.py`,
config flags default off) and hybrid claim retrieval with RRF + MMR
(`src/hermes_librarian/retrieve_hybrid.py`, `retrieval_mode` default `vector`,
`config.py:79`). So #261 is a re-verification against a stale snapshot, not a
response to a recorded reopening. If a proposal exists, it lives in GitHub
issue discussion, not the tree — link it on #277 before changing verdicts.

## #278 — Ranking paths traced

1. **Graph walk (default):** `beam_score` (`walk.py:76-91`):
   `composite = 0.4*sim + 0.4*(src_align*tgt_align)*prov_boost + 0.2*decay`,
   scaled by `magnitude/8`. Callers: `store_expand.py:151`,
   `graph_view.py:249`. Pane renders this score, no second formula
   (`graph_view.py:183-187,454-463`).
2. **ANN candidate generation:** cosine `1 - (embedding <=> q)`; explicitly
   not a weighted sum (`tests/test_score_contract.py:3-6`).
   `internal_rank` prefers walker `best_score`, falls back to ANN similarity
   (`provider_helpers.py:80-82`); legacy composite names are gone and tested
   absent (`tests/test_score_contract.py` legacy tests).
3. **Lexical + recency RRF (opt-in, default off):** `lexical_arm` /
   `recency_rrf` (`config.py:139-141`). Postgres `ts_rank_cd` list and/or
   newest-first list RRF-fused with vector seeds (`lexical.py:59-97`,
   `fusion.py:10-20`, k=60); fused `rank_score` overrides similarity in
   packing order (`provider_helpers.py:571-574`). Wired in
   `provider.py:1473-1518`; question routing can enable lexical per route.
4. **Hybrid claim retrieval (opt-in, `retrieval_mode=hybrid`):** claim ANN +
   turn claims + two-hop claim walk (+ optional lexical claims) RRF-fused
   (`retrieve_hybrid.py:114-121`), then MMR diversification
   (`fusion.py:36-58`, `lam=0.7`: `0.7*relevance + 0.3*(1-max_cosine)`),
   called at `retrieve_hybrid.py:158-163`.
5. **Packing order:** similarity primary, paste/noclaim tie-breaks; RRF
   `rank_score` wins when present (`provider_helpers.py:560-578`).
6. **Adaptive k (opt-in):** depth stop-rules over one ranked list, no new
   score (`adaptive.py:1-30`).

## #279 — Competing / dead formulas

- **Dead:** none found. `legacy_composite` / `recency_score` deleted
  (CORRECTIONS #8); AST test bans any new 3-term weighted sum outside
  `beam_score` (`tests/test_score_contract.py:126` area).
- **Competing, live but opt-in:** RRF (`fusion.py:10-20`) and MMR
  (`fusion.py:54`, a 2-term weighted sum the AST test does not catch because
  it only bans 3+ terms). `ts_rank_cd` is a third ranking signal inside the
  lexical arm. None is a *graph* scoring formula; all reorder retrieval
  results when their flags/mode are on.
- **Literal criteria text is now false:** "One scoring function in-tree
  (`beam_score`). No dead competing formulas" (`RELEASE_CRITERIA.md:93`) and
  "One named, documented scoring function" (`:102`) do not describe a tree
  containing `rrf_scores` and `mmr`, even default-off. CORRECTIONS #8's
  narrower claim — "`beam_score` is the only weighted-sum scorer" — is also
  strained by MMR's 2-term weighted sum.

## #280 — Compatibility verdict

**Compatible in default configuration; criteria wording must be amended or
the rows re-opened.** With `retrieval_mode=vector` and
`lexical_arm`/`recency_rrf` off, ordering is ANN similarity + `beam_score`
graph expansion exactly as the Met verdict describes, and byte-identical
behavior is asserted in code (`provider.py:1478-1481`). The opt-in layers do
not fork `beam_score`; they fuse ranked lists around it, per CORRECTIONS #8's
"no weighted sums" fusion rule (MMR excepted, see above).

Recommended resolution (maintainer decision): amend D-MVP-4/RQ-MVP-1 wording
to scope the single-rule claim — e.g. "`beam_score` is the only graph
weighted-sum scorer; opt-in retrieval fusion is reciprocal-rank only, MMR
diversification named and bounded" — and record this audit as the
re-verification evidence at the Sprint 1 candidate SHA. Flipping the rows to
Open is not warranted by default-path behavior; leaving the wording as-is
would keep a false Met.

## Defect spawns needed

1. **Doc drift / ambiguous requirement:** RELEASE_CRITERIA D-MVP-4/RQ-MVP-1
   wording vs RRF/MMR in-tree (above). Blocks #305 verdict until maintainer
   amends wording or re-opens rows.
2. **Defect (test gap):** `test_score_contract.py` AST check bans 3-term
   weighted sums only; MMR's 2-term weighted sum (`fusion.py:54`) evades it.
   Either whitelist MMR explicitly in the contract test or extend the check.
3. **Investigation:** confirm on #277 whether a reopening proposal exists in
   GitHub discussion; if not, record that #261 was snapshot re-verification.
