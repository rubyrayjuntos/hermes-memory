# Phase 2 — task-specific small models — design notes

**Status:** draft v0.1, 2026-12-03. Design notes only. Not a build plan and not approved. No model weights and no code in this change.

**Depends on:** the typed-fact spec (rules already cover the easy quantities), the retrieval-widening spec (a model runs only on an aggregate question the rules missed), and the competitor comparison (who already ships a small model, and who ships an LLM wearing a reranker's name).

## 1. Principle

**Compute-aware memory.** A small model is justified only for a step the deterministic rule lost, on the turns a question actually retrieved, with the output cached. It is not a second general LLM, and it is not loaded on the default prefetch path.

Cognee already has an optional GLiNER2 extractor beside a default of one LLM call per chunk. A-MEM already embeds with `all-MiniLM-L6-v2` and ranks with BM25. Mem0's optional Hugging Face reranker defaults its model string to `BAAI/bge-reranker-base`. Graphiti's class named `OpenAIRerankerClient` defaults to `gpt-4.1-mini`. The wedge is: use the small local model for the residue, and do not call a chat model to rerank.

## 2. Hardware

Target machine: a laptop NVIDIA T1000, 4 GB, plus CPU. The in-process embedder is already ONNX: `fastembed` loads `nomic-ai/nomic-embed-text-v1.5` ([embed.py](../../../src/hermes_memory/embed.py), `LOCAL_MODEL_ID`). The Hub record for that repo, read 2026-12-03, reports 136,731,648 parameters, Apache-2.0, and a repository storage of about 4.2 GB because the repo holds more than the quantized ONNX file fastembed loads. The resident ONNX size on the T1000 was **not measured**.

Budget for anything new:

- One extra model resident at a time, beside the embedder.
- Prefer an ONNX export so it shares the runtime already in the process.
- Prefer under about 150M parameters. `bge-reranker-v2-m3` is 567,755,777 parameters (Apache-2.0, Hub storage about 8.0 GB). It does not fit this budget beside the embedder. `bge-reranker-base` is 278,044,931 parameters (MIT, Hub storage about 4.5 GB). Weights alone are on the order of a gigabyte at fp32. It is a fallback, fp16, not the default.
- Latency figures from other people's blogs are not copied here. No T1000 timing was measured. The evaluation section is how those numbers get produced. Any millisecond claim not measured on this GPU is unverified.

## 3. Candidates by step

Hub parameter counts below come from the Hugging Face model records read on 2026-12-03 (`safetensors.total_parameters`), except the GLiNER sizes, which are the model card's own table because that repo's safetensors count was empty. Licenses are the Hub `license` field or the card table.

### 3.1 Entities and claims — zero-shot NER

| Candidate | Id | Size | License | ONNX | Fit |
|---|---|---|---|---|---|
| GLiNER small v2.1 | [`urchade/gliner_small-v2.1`](https://huggingface.co/urchade/gliner_small-v2.1) | 166M on the card table (v2.1: small 166M, medium 209M, large 459M, multi 209M) | Apache-2.0 | [`onnx-community/gliner_small-v2.1`](https://huggingface.co/onnx-community/gliner_small-v2.1) exists | the one to try |
| GLiNER large v2.1 | `urchade/gliner_large-v2.1` | 459M on the same card table | Apache-2.0 | not checked | poor default on 4 GB |
| GLiREL large | [`jackboyla/glirel-large-v0`](https://huggingface.co/jackboyla/glirel-large-v0) | safetensors count empty; repo storage about 3.7 GB; license field empty | unverified | not seen | do not load beside the embedder |

GLiNER is zero-shot: the label set is the caller's (`person`, `project`, `money`, `duration`), which matches "do not fine-tune before the rules have been measured." Relation extraction stays on `extract_assertions` (`is` / `uses`) until a small relation ONNX is shown. GLiREL-large is the wrong size.

Paper: [arXiv:2311.08526](https://arxiv.org/abs/2311.08526). Latency on a T1000: unverified.

Evaluate on the eval database, no answer model: run GLiNER small over a hand-labeled slice of authored turns. Compare entity precision and recall to the current rules. Cache accepted entities as `turn_entity` rows with `extractor=gliner_small_v2.1`. A second pass over the same span ids must not reload the model into a new result (idempotent unique key). Report CPU p50/p95 and GPU p50/p95, and the process RSS with the nomic ONNX already loaded.

### 3.2 Quantities, dates, units, currency

Deterministic first. This step should not start with a neural tagger.

| Candidate | What it is | Size | License | When |
|---|---|---|---|---|
| The rules in the typed-fact spec | regex for `$`, counts, durations, explicit dates | none | this repo | always, write time |
| Duckling | rule-based dates, numbers, durations | a binary, not a GPU model | **not re-read**; confirm `LICENSE` at [github.com/facebook/duckling](https://github.com/facebook/duckling) before vendoring | only if the rules' date recall on the labeled slice is the bottleneck |
| spaCy `en_core_web_sm` | small pipeline, entity ruler can add money and date patterns | size **unverified**; confirm on [spacy.io/models/en](https://spacy.io/models/en). Library license MIT ([explosion/spaCy](https://github.com/explosion/spaCy)) | MIT for the library; model license confirm on the model page | a CPU fallback, not a GPU resident |

A learned tagger is in scope only for the residual the rules abstain on ("a couple", "about seventy"), and only inside the query-time arm. Evaluate as precision and recall on the labeled slice, against the rules alone. If the tagger does not beat the rules on precision, it does not ship. Latency: unverified until that run.

### 3.3 Question-type router

LongMemEval's published types are single-session-user, single-session-assistant, single-session-preference, multi-session, knowledge-update, and temporal-reasoning. They are not `count` / `sum` / `latest`. A classifier trained only on the official type will not route aggregation. The training label is a route assigned from the question text (the keyword rules are the seed labels; a human corrects the disagreements). The official type is a feature.

| Candidate | Size | License | Why this one |
|---|---|---|---|
| Logistic regression on the frozen nomic embedding of the question | a few kilobytes on top of an embedding prefetch already computes | BSD for scikit-learn; confirm on the installed package | no second encoder, no GPU |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` fine-tuned as a classifier | 22,714,113 parameters, Apache-2.0, Hub storage about 865 MB | [card](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2) | only if the linear head loses |

Evaluate: agreement with the hand route on a held-out part of the eval question file, then end-to-end accuracy by route against the keyword router. The learned head replaces the keywords only if it wins that comparison. Inference latency target is "the embedding plus a dot product" for the linear head. A millisecond number is unverified.

### 3.4 Cross-encoder reranker

Use this only after the lexical arm and a larger `vector_k` have been measured. Reranking cannot retrieve a session that never entered the candidate list. It can fix order among candidates that did.

| Candidate | Parameters | License | Hub storage | Decision |
|---|---|---|---|---|
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | 22,714,113 | Apache-2.0 | ~865 MB | first reranker |
| `BAAI/bge-reranker-base` | 278,044,931 | MIT | ~4.5 GB | only if MiniLM does not move gold-session coverage, fp16, not beside GLiNER |
| `BAAI/bge-reranker-v2-m3` | 567,755,777 | Apache-2.0 | ~8.0 GB | do not use on this GPU |
| Graphiti-style `gpt-4.1-mini` rerank | a chat model | API | n/a | contradicts compute-aware memory |

Evaluate on the eval database, answer-only: rerank the top 48 vector-plus-lexical hits down to the injection cap. Report gold-session coverage and accuracy against the unrereranked arm, plus CPU and GPU p95 and RSS. ONNX export of MiniLM is a prerequisite for shipping; a PyTorch-only load is a measurement, not the deployment.

### 3.5 Contradiction and supersession — NLI

The timeline already decides when both values were extracted (typed-fact and temporal specs). NLI is for the residue: two spans the rules did not structure, and a knowledge-update question that needs to know they conflict.

| Candidate | Parameters | License | Notes |
|---|---|---|---|
| `cross-encoder/nli-deberta-v3-small` | 141,897,731 | Apache-2.0 | Hub storage ~4.1 GB (the repo holds extra files, including ONNX history). Labels contradiction / entailment / neutral. [card](https://huggingface.co/cross-encoder/nli-deberta-v3-small) |
| `microsoft/deberta-v3-xsmall` as a base to fine-tune | safetensors count empty; repo ~913 MB | MIT | smaller base; the fine-tune does not exist yet. [card](https://huggingface.co/microsoft/deberta-v3-xsmall) |

Do not run NLI on every turn pair. Run it on the two or three spans a `latest` question retrieved when no functional claim exists. Cache the verdict on the pair of span ids. Evaluate against the existing NYC → Austin timeline tests (the model must not contradict the timeline when the timeline has both values) and against a hand-labeled residue set. Latency: unverified. fp32 weights are about 142M × 4 bytes, on the order of 570 MB, which can sit beside nomic if the reranker and GLiNER are not also resident. That "on the order of" is arithmetic from the parameter count, not a measured allocation.

### 3.6 Turn salience instead of `_is_noise`

`turn_filter.py` is a length and acknowledgement heuristic. The dev spec's Spec 0 already exempts short user turns that carry an assertion, because a 14-character "I live in NYC." was being dropped. A classifier that learns "short means noise" repeats that bug.

| Candidate | Size | When |
|---|---|---|
| Keep the heuristic | none | until a head beats it on the golden fixture, including the short-fact cases |
| Linear head on the nomic embedding of the turn | kilobytes | the only learned candidate in this note |

Evaluate: false-negative rate on the golden fixture's short factual user turns must be zero. Precision on acknowledgement turns ("ok", "thanks") stays high. A model that drops a short fact does not replace `_is_noise`. Training data is the eval database only after a human label, not after a model label.

## 4. What not to load at once

On a 4 GB card with nomic resident, the allowed pair is nomic plus one of: GLiNER small, MiniLM reranker, or DeBERTa-v3-small NLI. Not two of those, and not `bge-reranker-v2-m3`. The query-time arm loads the one model its route needs and unloads it, or the process simply does not load the others. Measure RSS before calling any of this shippable.

## 5. Evaluation rules

Same harness rules as the retrieval spec. Throwaway `*_eval` database, built with the real migrations, no `--reuse-dsn`, no `:5450`, no `:5452`. These measurements do not call the answer model except the reranker arm's accuracy report, which is answer-only and reuses stored embeddings. Reports go under `docs/evals/` with the model id, the SHA of this repo, the parameter count, the device (`cpu` or `cuda`), p50/p95, and RSS. A missing latency cell stays blank. It is not filled from a different GPU.

## 6. Open questions

1. Is the T1000 available to the eval harness, or only CPU in CI? GPU numbers wait for that machine. CPU numbers can be collected anywhere and must be labeled CPU.
2. GLiNER's 166M figure is the model card table, not a safetensors count. Re-check the file that ONNX would actually load before reserving VRAM.
3. Duckling's license was not opened. Do not vendor it on the strength of this note.
4. Should the router train on the in-progress 181 questions or wait for the finished 500? The 181 contain no temporal or knowledge-update items, so a head trained there cannot be trusted on those routes.

## Changelog

| Version | Created | Modified | Author | Notes |
|---|---|---|---|---|
| 0.1 | 2026-12-03 | 2026-12-03 | Cursor cloud agent | Phase 2 notes. Candidates, licenses, and Hub parameter counts. No T1000 latencies invented. |
