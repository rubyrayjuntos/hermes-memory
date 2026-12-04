# Accessibility and efficiency

**Status:** plan, 2026-12-04. Not a result. Every metric on this page is **not measured yet**.

Accuracy stays the record in [README.md](README.md). A memory that is accurate only on a large GPU, a hosted model, or a machine with a lot of RAM is not the product this plan measures. Modest-hardware performance is a release metric starting with this plan.

A release records the metrics below for the baseline and for each module it turns on. A missing run is written **not measured yet**. A release does not fill the gap with a guess. This plan does not replace the accuracy exits already in [ROADMAP.md](../../ROADMAP.md).

## Metrics

Recorded beside accuracy, for the same questions and the same database.

| Metric | What it answers | Status |
|---|---|---|
| LLM calls per 100 turns | How often a general-purpose LLM was invoked for memory work | not measured yet |
| Cost per correct answer | What a right answer cost, when the API returns a price | not measured yet |
| Peak RAM | Resident memory at the high-water mark | not measured yet |
| Peak VRAM | GPU memory at the high-water mark | not measured yet |
| CPU-only behavior | Whether the same answers return with no GPU | not measured yet |
| Offline functionality | Whether recall works with the network off, after models that are needed are already local | not measured yet |
| Retrieval latency | Time to build the memory block | not measured yet |
| Ingestion throughput | Time to store a known body of turns | not measured yet |
| Bytes or data sent off the machine | What left, and how much | not measured yet |
| Per-module accuracy gain | Accuracy with that module on, minus the baseline | not measured yet |

Latency and throughput figures already cited from a file in [README.md](README.md) stay there. They are not copied here, and they are not a substitute for the rows above.

## Baseline: zero extra LLM calls

The baseline configuration is the one a release measures first. Its rule is that the memory provider adds no general-purpose LLM call.

Matching the v1.0.1 defaults in `src/hermes_memory/config.py`:

- `retrieval_mode: vector`
- `extract_mode: rules_only`
- `HYBRID_AGE_EMBED_URL` unset, so embeddings stay in-process
- `HYBRID_AGE_EXTRACT_URL` and `HYBRID_AGE_EXTRACT_MODEL` unset
- every optional module off

Embeddings and deterministic rules are not a general-purpose LLM. The Hermes chat model that writes the reply is outside the provider. It is not counted as an extra memory call. Whether a real run stayed inside this rule is **not measured yet**. The name of the configuration is the rule. It is not a measured call count.

## One module at a time

After the baseline file exists, enable one optional module, leave the others off, and record the same metrics. The gain is that run minus the baseline. Do not enable two new modules in one arm.

The modules to isolate are the optional ones on the roadmap, in the order they become flag-off code: typed quantities, the lexical arm, question-type routing, adaptive k, cached query-time extraction, docs-as-memory, and each small model in its own patch. Each of those is planned. None has an accessibility file yet.

## Reference hardware

Three machines. A report names which one ran. A machine that did not run stays **not measured yet**.

| Machine | Role |
|---|---|
| Ray's Quadro T1000, 4 GB GPU | The GPU target already named in the Phase 2 notes. GPU timings on it are not measured yet. |
| A CPU-only machine | No GPU. The exact model is not named in this plan. |
| A machine with 8–16 GB of RAM | The modest-RAM target. The exact model is not named in this plan. |

Peak RAM on the 8–16 GB machine, peak VRAM on the T1000, and a CPU-only pass are all part of the release note once a module is a candidate to turn on. Until a log is in the repo, the release says **not measured yet**.
