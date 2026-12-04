# Module manifest contract

**Status:** contract v0.1, 2026-12-04. The loader in `src/hermes_memory/module_manifest.py` reads `modules/*/manifest.yaml` and refuses unknown keys. The reference module is [`modules/reference`](../../../modules/reference/README.md). Its resource lines are **not measured yet**. Batched writes are not part of this loader.

**Builds on:** the Sprint 0 seam in [the installer design](2026-12-03-installer-cli-design.md) and `load_manifest` in `src/hermes_memory/librarian_install.py`. Sprint 1 of [ROADMAP.md](../../../ROADMAP.md) is this build.

**Not this file:** `src/hermes_memory/plugin.yaml` is the Hermes plugin entry (name, version, pip dependencies). It is not a memory-module manifest.

## What a module declares

Every module file declares the fields below. Names are the contract. Unknown keys are refused. The installer and the doctor copy `resources` and `data_exposure` from the file. They do not keep a second sentence about RAM, VRAM, or what leaves the machine.

| Field | Meaning |
|---|---|
| `name` | Module id. One file, one id. |
| `slot` | Where the module runs. One of `write`, `retrieval`, `rank`, `background`. |
| `enabled` | Boolean flag. Shipped modules set `false`. Off is the default. |
| `capability` | One id for what the module adds, such as `vector-recall` or `lexical-arm`. |
| `memory_types` | Which of the six types the module reads or writes. The closed list is `episodic`, `semantic`, `documentary`, `preference`, `procedural`, `work`. |
| `dependencies` | Other module ids, and package or command requirements. Empty if it stands alone. |
| `resources` | `ram`, `vram`, `cpu`, `disk`. What the module needs, not a benchmark of the host. |
| `external_inference` | `uses` is `yes` or `no`. `which` names the model or URL when the answer is yes. |
| `data_exposure` | What leaves the machine. `none` is a real answer. A URL, a vendor, or a payload class is the other. |
| `lifecycle` | `install`, `migrate`, `disable`, `remove`. Disable keeps stored conversations. Remove drops only that module's rows. |
| `evaluation` | `results` is a link to a file under `docs/evals/` or an external report. `benefit` is the measured gain. `limits` is what it does not do. |
| `compatibility` | `core` is the package version. `schema` is the migration id the module expects. |
| `provenance` | How a derived row points at its evidence (span id, turn id, file path, hash). `rule` is required. |
| `table` | The relation the doctor checks. A missing table is drift. |

If a manifest says **not measured yet**, that is what the installer and the doctor show.

## Supported vs planned

Checked against this tree. **Supported** means the loader stores the field and a bad value names what to fix. **Planned** means the contract still wants it and this loader does not do it.

| Field | In the code today | Support |
|---|---|---|
| `name` | Required on `modules/*/manifest.yaml`. | Supported |
| `slot` | One of `write`, `retrieval`, `rank`, `background`. | Supported |
| `enabled` | Required boolean. `modules/reference/manifest.yaml` sets `false`. | Supported |
| `capability` | One id per module file. Config switches on `HybridAgeConfig` are unchanged. | Supported |
| `memory_types` | The six names are the only vocabulary the loader accepts. | Supported |
| `dependencies` | Per-module list of module ids, packages, commands, or env var names. A missing module id is an error. | Supported |
| `resources` | The installer and `hermes-memory-doctor` print `ram`, `vram`, `cpu`, and `disk` from the file. Values are not measured yet. | Supported |
| `external_inference` | `uses` is `yes` or `no`, plus `which`. The reference module is `uses: no`. A password in `which` is refused. | Supported |
| `data_exposure` | The installer and the doctor print `leaves_machine` as written. Bytes that leave the machine are not measured yet. | Supported |
| `lifecycle` | `install`, `migrate`, `disable`, and `remove` are required text. `migrate` is a file under `modules/<name>/`, not `sql/migrations`. It runs only when `enabled` is true and is recorded in `migration_history`. Disable does not delete conversations. | Supported |
| `evaluation` | `results`, `benefit`, and `limits` are required. `results` may be empty until a run exists. | Supported |
| `compatibility` | `core` and `schema` are required. The reference module pins core schema `V24`. Its own apply is `module:reference:V1` in `migration_history`, not a core `V` file. | Supported |
| `provenance` | `rule` is required. `span_id`, `turn_id`, `file_path`, and `hash` are optional. | Supported |
| `table` | `hermes-memory-doctor` reports drift when this relation is missing. | Supported |
| batched writes | Not a manifest field. The module interface does not take a batch yet. | Planned |

### Memory types and today's rows

The six names are the contract. They are not a claim that each type already has a module.

| Type | Closest thing in v1.0.1 | Status |
|---|---|---|
| `episodic` | Conversation spans, and the AGE Session/Turn flower | Stored. Not labelled by a manifest. |
| `semantic` | `claims` | Stored. Not labelled by a manifest. |
| `documentary` | File ingest in `src/hermes_memory/ingest.py` | Stored. Not labelled by a manifest. |
| `preference` | `doc_type` `user_preference` on a memory write (`provider.py`) | A doc type string. Not a module type. |
| `procedural` | `doc_type` `standard_operating_procedure` on file ingest (`ingest.py`) | A doc type string. Not a module type. |
| `work` | `sql/migrations/V23__work_memory.sql`, behind `work_capture: false` | Tables exist. Default off. |

## Example: the core, as it behaves today

This block is the contract applied to the default provider. It is not a file on disk. `load_manifest()` reads `modules/*/manifest.yaml` and does not read this example. Resource lines are **not measured yet** on purpose. Do not replace them with a guess.

```yaml
name: core
capability: vector-recall
memory_types:
  - episodic
  - semantic
  - documentary
  - preference
  - work
dependencies: []
resources:
  ram: not measured yet
  vram: not measured yet
  cpu: not measured yet
  disk: not measured yet
external_inference:
  uses: no
  which: none
data_exposure:
  leaves_machine: none on the default path
  notes: >
    In-process embeddings and rules stay on the machine.
    Opt-in HYBRID_AGE_EMBED_URL or HYBRID_AGE_EXTRACT_URL sends text
    to that URL. The Hermes chat model is outside this module.
    Bytes sent off the machine are not measured yet.
lifecycle:
  install: whole-plugin hermes-memory-install
  migrate: sql/migrations through V24, not a module file
  disable: config flags, not a module operation
  remove: whole-plugin uninstall
evaluation:
  results: docs/evals/README.md
  benefit: >
    Tiered injection has a recorded comparison in that file.
    A per-module accuracy gain for vector-recall is not measured yet.
  limits: >
    Default answering is vector retrieval. The graph is written and
    is not on the prompt path. procedural is a doc type on file
    ingest, not its own module.
compatibility:
  core: "1.0.2"
  schema: V24
provenance:
  rule: >
    Claim rows point at evidence spans (V18). Conversation text stays
    on the span. The reference module states its own rule. This block
    is not loaded.
```

Support inside that example, field by field:

| Field | Support in this example |
|---|---|
| `capability` | Supported by the loader. This example is not a module file. Vector prefetch still exists on the provider. |
| `memory_types` | Supported. The core's rows cover episodic, semantic, documentary, preference, and work. `procedural` is only a file-ingest doc type, so this example does not list it as a type the core owns. |
| `dependencies` | Supported on a module file. This example is not loaded, so nothing checks this empty list. |
| `resources` | Supported. The values in this example are not measured yet, and they are not the text the installer prints. The installer prints `modules/reference/manifest.yaml`. |
| `external_inference` | Supported. The default config matches `uses: no`. This example is not the file that says so. |
| `data_exposure` | Supported. The note describes the default and the opt-in. Bytes sent are not measured yet. |
| `lifecycle` | Supported on a module file. Whole-plugin install and uninstall still exist beside the per-module flag. |
| `evaluation` | Supported. The tiered-injection file exists. This example's link is not read. |
| `compatibility` | Supported. The package version is `1.0.2`. This example is not a pin the loader checks. |
| `provenance` | Supported on a module file. Evidence spans still exist in `sql/migrations/V18__claims_evidence.sql`. |
| `slot`, `enabled`, `table` | Supported on a module file. This core block does not declare them. |

## Reference module

The fixture module is [`modules/reference`](../../../modules/reference/README.md). A contributor copies that directory instead of editing the core. It has its own `capability`, a short `memory_types` list, and `external_inference.uses: no`. `evaluation.results` is empty until a run exists, and the benefit line says **not measured yet**. `enabled` is `false`. Its table migration is `modules/reference/migrations/V1__reference_note.sql`. Core migrate does not run that file. Enabling the module applies it and records `module:reference:V1` in `migration_history`.

`hermes-memory-install` (through the front door) and `hermes-memory-doctor` show `resources` and `data_exposure` from that manifest. They do not keep a second copy of those claims in code. The visualizer page that will show the same lines is still Sprint 2.
