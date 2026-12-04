# Module manifest contract

**Status:** contract v0.1, 2026-12-04. Documentation only. The loader does not read these fields yet. Not a schema migration.

**Builds on:** the Sprint 0 seam in [the installer design](2026-12-03-installer-cli-design.md) and `Sprint0Manifest` in `src/hermes_memory/librarian_install.py`. Sprint 1 of [ROADMAP.md](../../../ROADMAP.md) is the build. This file is the field list that build has to honor.

**Not this file:** `src/hermes_memory/plugin.yaml` is the Hermes plugin entry (name, version, pip dependencies). It is not a memory-module manifest.

## What a module declares

Every module, including the core and the planned reference module, declares the fields below. Names are the contract. Unknown keys are refused once a loader exists. Until then, nothing in the install path parses a module file.

| Field | Meaning |
|---|---|
| `capability` | One id for what the module adds, such as `vector-recall` or `lexical-arm`. |
| `memory_types` | Which of the six types the module reads or writes. The closed list is `episodic`, `semantic`, `documentary`, `preference`, `procedural`, `work`. |
| `dependencies` | Other module ids, and package or command requirements. Empty if it stands alone. |
| `resources` | `ram`, `vram`, `cpu`, `disk`. What the module needs, not a benchmark of the host. |
| `external_inference` | `uses` is `yes` or `no`. `which` names the model or URL when the answer is yes. |
| `data_exposure` | What leaves the machine. `none` is a real answer. A URL, a vendor, or a payload class is the other. |
| `lifecycle` | `install`, `migrate`, `disable`, `remove`. Disable keeps stored conversations. Remove drops only that module's rows. |
| `evaluation` | `results` is a link to a file under `docs/evals/` or an external report. `benefit` is the measured gain. `limits` is what it does not do. |
| `compatibility` | `core` is the package version. `schema` is the migration id the module expects. |
| `provenance` | How a derived row points at its evidence (span id, turn id, file path, hash). |

`resources` and `data_exposure` are the fields the installer and the visualizer will read. They will not ship a hardcoded sentence about RAM, VRAM, or what leaves the machine. If the manifest says **not measured yet**, that is what the installer and the page show.

## What v1.0.1 already does

Checked against the tree on 2026-12-04. "Planned" means the contract requires it and no loader stores it.

| Field | In the code today | Planned |
|---|---|---|
| `capability` | No module field. Switches live on `HybridAgeConfig`: `retrieval_mode`, `extract_mode`, `tiered_injection`, `work_capture` (`src/hermes_memory/config.py`). | One capability id per module. |
| `memory_types` | No enum. Some stored rows match a type. See the mapping below. | The six names are the only vocabulary. |
| `dependencies` | `plugin.yaml` lists pip dependencies for the whole plugin. `ManifestModule` has `name` and `enabled` only. `Sprint0Manifest.modules()` returns `()`. | Per-module dependencies. |
| `resources` | Not declared. Not measured. | Installer and visualizer read `ram`, `vram`, `cpu`, `disk` from the manifest. |
| `external_inference` | Not a manifest field. Empty `HYBRID_AGE_EMBED_URL` means in-process embeddings. `extract_mode` defaults to `rules_only`. Setting `HYBRID_AGE_EXTRACT_URL` and `HYBRID_AGE_EXTRACT_MODEL` opts into a model. | `uses: yes` or `uses: no`, plus `which`. |
| `data_exposure` | Not a field. `_redact_secrets` redacts secrets before the prompt block. Bytes that leave the machine are not measured yet. | The manifest states what leaves. Readers quote that text. |
| `lifecycle` | `hermes-memory-install` and `hermes-memory-uninstall` act on the whole plugin. Schema migrations run through `V24__noun_label_slug_index.sql` (V4 and V5 were never used). A config flag can turn a behavior off. There is no per-module install, migrate, disable, or remove. | Those four operations, per module. |
| `evaluation` | [docs/evals/README.md](../../evals/README.md) records tiered injection. No module has an `evaluation` link. | `results`, `benefit`, and `limits`. |
| `compatibility` | Package version `1.0.1` in `pyproject.toml` and `plugin.yaml`. No per-module core or schema pin. | `core` and `schema`. |
| `provenance` | Claim evidence and span ids exist (`sql/migrations/V18__claims_evidence.sql`). A manifest block that states the rule does not. Delete propagation for every derived table is a Sprint 1 goal, not a loaded field. | An explicit link from each derived memory to its evidence. |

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

This block is the contract applied to the default provider. It is not a file on disk. `load_manifest()` does not read it. Resource lines are **not measured yet** on purpose. Do not replace them with a guess.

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
  migrate: sql/migrations through V24, not per module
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
  core: "1.0.1"
  schema: V24
provenance:
  rule: >
    Claim rows point at evidence spans (V18). Conversation text stays
    on the span. A manifest field does not state this yet.
```

Support inside that example, field by field:

| Field | Support in this example |
|---|---|
| `capability` | Planned as a field. The behavior (vector prefetch) exists. |
| `memory_types` | Partial. The six names are the contract. The core's rows cover episodic, semantic, documentary, preference, and work. `procedural` is only a file-ingest doc type, so this example does not list it as a type the core module owns. |
| `dependencies` | Planned. The empty list matches "no module loader," not a checked graph. |
| `resources` | Planned. Values are not measured yet. |
| `external_inference` | Partial. The default config matches `uses: no`. The field itself is planned. |
| `data_exposure` | Planned. The note describes the default and the opt-in. It is not measured. |
| `lifecycle` | Partial. Plugin install, schema migrate, and plugin remove exist. Per-module operations are planned. |
| `evaluation` | Partial. The tiered-injection file exists. The link field is planned. |
| `compatibility` | Partial. The version strings exist on the package. The field is planned. |
| `provenance` | Partial. Evidence spans exist. The field is planned. |

## Reference module

Sprint 1's fixture module is the reference module. It is planned, not shipped. A contributor copies it instead of editing the core. It will use this same shape, with its own `capability`, a short `memory_types` list, and `external_inference.uses: no`. Its `evaluation.results` link stays empty until a run exists, and the benefit line says **not measured yet**.

The installer and the visualizer, when those readers land, show `resources` and `data_exposure` from that manifest. They do not keep a second copy of those claims in code.
