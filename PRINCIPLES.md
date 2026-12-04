# Principles

Hermes Memory is a local-first, modular memory platform. The core stays small. These seven principles are the philosophy a module is expected to keep.

## 1. Intelligence should be accessible

A person should be able to run useful memory on a machine they already have. The core path does not require a data center, a hosted model, or a high-end GPU. Modest hardware is part of the product.

## 2. Computation should be purposeful

This is computational proportionality: use no more general-purpose LLM than the task needs, and no less than it deserves.

A general-purpose LLM is the right tool for complex interpretation and for synthesis that is genuinely ambiguous. It is the wrong default for a count, a date difference, or an exact name.

| Operation | Approach |
|---|---|
| Counts and sums | SQL aggregation |
| Dates and durations | Deterministic code |
| Exact terms | Lexical search |
| Similarity | Embeddings |
| Relationships | Graph algorithms |
| Question type | Rules, or a small classifier |
| Relevance | A lightweight reranker |
| Complex interpretation and ambiguous synthesis | The LLM |

Some of these approaches are already how the core behaves. Some are planned modules. The [roadmap](ROADMAP.md) says which. This table is not a benchmark. Speed, cost, and accuracy for each row are not measured yet, unless a file under [docs/evals/](docs/evals/README.md) says otherwise.

## 3. Memory belongs to its owner

The person whose machine holds the memory decides what is stored, what is deleted, and what may leave. One owner's delete does not remove another owner's rows.

## 4. Intelligence should be inspectable

A person can see what was stored, which module wrote it, and why a recall returned it. A derived memory points at the evidence it came from.

## 5. Complexity should be optional, with graceful degradation

The core works with every optional module off. A module turns on by itself and turns off without taking the core down. If a module cannot run — no GPU, no network, not installed — the core still answers. The answer may be less capable. It is still an answer.

## 6. Claims need evidence

A claim about accuracy, speed, cost, or hardware is measured, reproducible, and paired with its tradeoff. A number without a source file is not a result. Where there is no measurement, write **not measured yet**.

## 7. The community has a voice

Design talk happens in [GitHub Discussions](https://github.com/rubyrayjuntos/hermes-memory/discussions). Bugs and tasks happen in [issues](https://github.com/rubyrayjuntos/hermes-memory/issues). That is the whole channel for now. RFCs come later, once there are contributors. There is no governance board.
