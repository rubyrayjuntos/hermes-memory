# Evaluation record

This page is the tiered-injection record that used to sit in the repository README.
Every figure below is copied from the JSON file named in its section, or from a
string inside that JSON. A finished LongMemEval-S score on all 500 questions is
not in this repository.

Accessibility and efficiency (calls, cost, RAM, VRAM, CPU-only, offline,
latency, throughput, bytes off the machine, per-module gain) are specified in
[accessibility-and-efficiency.md](accessibility-and-efficiency.md). Those
metrics are not measured yet. This page does not preview them.

There were three rounds of live-model evals before tiered injection became the
default. The first round was null, and it's included here because it shaped the
next two. Every round used `anthropic/claude-sonnet-5` at temperature 0 with a
fixed seed. Both conditions had the same tools, and grading was blind against a
rubric frozen before any answers existed. "Off" means `tiered_injection: false`
(unlimited full spans). "On" means tiered injection.

## T8.4: 40 single-fact questions. Null result.

Source: [`t84_final_graded_report.json`](t84_final_graded_report.json)

| | off | on |
|---|---|---|
| Mean score (n=38 per condition; 2 excluded per side for ground-truth defects) | 0.816 | 0.803 |
| Delta (on − off) | | −0.013 |
| Avg tokens per API call | 2,620 | 2,939 |
| Pointer-follow rate ("on" run) | | 12/40 (0.30) |
| Negative controls answered correctly | 4/4 | 4/4 |

Tiering did not help here. These questions each need one fact. That fact either already fits
in the full-span budget or the model searches for it, so pointers have nothing to add. The
default stayed off through this round, and the next round tested that explanation directly.
The grading for this round also turned up a redaction gap, which was fixed before any further
hosted calls (see the v1.0.0 changelog, Security).

## T8.4b: 10 two-fact questions. Positive, but too small to trust.

Source: [`t84b_final_graded_report.json`](t84b_final_graded_report.json)

| | off | on |
|---|---|---|
| Mean score | 0.450 (n=10) | 0.611 (n=9; 1 excluded as a harness artifact) |
| Delta (on − off) | | +0.161 |
| Avg tokens per API call | 2,823 | 4,081 |
| Pointer-follow rate ("on" run) | | 7/10 (0.70) |

This was the regime pointers were expected to help in, and the scores moved that way. It was
not treated as a pass. With n=9/10 the sample was small, the "off" baseline looked unusually
low, and the token cost per call rose. The "+45%" summary is the string in
`t84c_final_report.json` → `decision_criteria_check` ("T8.4b's +45% raw token increase").
The token fields above are off 2823, on 4081. Rationale:
[`docs/hermes-memory-dev-spec.md`](../hermes-memory-dev-spec.md) §8.5.3.

## T8.4c: 30 fresh multi-span questions + 5 single-fact controls. Pass.

Two blind graders, criteria fixed in advance.
Source: [`t84c_final_report.json`](t84c_final_report.json)

| | Grader 1 | Grader 2 |
|---|---|---|
| All 35: off → on | 0.457 → 0.600 (+0.143) | 0.457 → 0.643 (+0.186) |
| 30 multi-span: off → on | 0.400 → 0.567 | 0.400 → 0.617 |
| Multi-span paired delta (95% CI) | +0.167 (0.069–0.264) | +0.217 (0.126–0.307) |
| Multi-span win / loss / tie (on vs off) | 11 / 1 / 18 | 13 / 0 / 17 |
| 5 single-fact controls: off → on | 0.800 → 0.800 | 0.800 → 0.800 |
| Tokens per correct point: off → on | 6,125 → 6,836 | 6,125 → 6,378 |

- Grader agreement: 62/70 (0.886).
- Tokens per call: off 2,799, on 4,101 (`tokens_per_call.pct_increase` 46.5).
- All 4 pre-committed criteria pass (`all_4_criteria_pass: true`). The tokens-per-point
  criterion is recorded as a "borderline-pass".
- `spend_usd` is 1.445242.

Caveats, also recorded in `docs/hermes-memory-dev-spec.md` §8.5.3:

- The second grader was an independent subagent, but probably from the same model family. It
  was not a different model or a human.
- n=5 is a small control arm.
- Individual fact anchors repeat across some of the 30 question pairs.

**Result:** `tiered_injection` defaults to `true` from v1.0.0 onward. The recorded cost on
this round is `tokens_per_call.pct_increase` 46.5, in exchange for better answers on questions
that need several facts. Set `tiered_injection: false` to opt out.

## LongMemEval

A full LongMemEval run (500 questions) was in progress on v1.0.1 and is not a finished accuracy figure. The v1.0.2 re-run is prepared in [`longmemeval/500_run/RUNBOOK.md`](longmemeval/500_run/RUNBOOK.md) and is not measured yet.

A 20-question dry run exists ([`longmemeval/dryrun_20q_final_report.json`](longmemeval/dryrun_20q_final_report.json)).
With 3–4 questions per category, it is too small to read as an accuracy result, so this page
does not quote its scores. It was useful as a shakedown, and it surfaced:

- the issues below (#118, #119, #123);
- `ingest_timing.evidence_turns_dropped_to_noise_filter` is the string `10/381` in that file.

Full results, with methodology and those caveats, will land in a later release.

## Issues named by the dry run

Status checked 2026-12-03:

- [#118](https://github.com/rubyrayjuntos/hermes-memory/issues/118) was open when this dry run was written. It is closed in #133: graph string values are bound as an agtype map. The dry-run report still names the old failure.
- [#119](https://github.com/rubyrayjuntos/hermes-memory/issues/119) (open): under very heavy write bursts,
  a memory write can be dropped with only a WARNING log line, when both the queue and its
  durable outbox fallback are saturated.
- [#123](https://github.com/rubyrayjuntos/hermes-memory/issues/123) (closed in v1.0.1): the dry-run
  report still names the unscoped noun-table read. The fix scopes the lookup to the current
  turn. See the v1.0.1 changelog. The growth-check timings in that changelog (mean, stdev, r)
  stay there; this page does not repeat them.
- [#125](https://github.com/rubyrayjuntos/hermes-memory/issues/125) (open): a passport-isolation
  property test fails on a clean `main` checkout (pre-existing, not a v1.0.0 regression). The
  changelog records no known user-facing impact.

## Other files in this directory

Rubrics and earlier harness notes live beside the JSON:

- [`t84_grading_rubric.md`](t84_grading_rubric.md)
- [`t84b_grading_rubric_addendum.md`](t84b_grading_rubric_addendum.md)
- [`t84c_grading_rubric_and_decision_criteria.md`](t84c_grading_rubric_and_decision_criteria.md)

The T8.4c rubric was frozen before the run. It still describes the pre-decision default
(`tiered_injection: false`). The flip is recorded in the v1.0.0 changelog and in
`src/hermes_memory/config.py`, not by editing that frozen rubric.
