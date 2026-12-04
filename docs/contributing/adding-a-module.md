# Adding a module

A module is an optional capability. The core stays the memory people get with every module off. This page is how to add one without editing that core.

The [readiness rule](../../ROADMAP.md#readiness) still decides when this project invites module authors. This page is the how-to. It is not that invitation.

Read these first:

- [PRINCIPLES.md](../../PRINCIPLES.md) — the seven principles. A module keeps them.
- [The module manifest contract](../superpowers/specs/2026-12-04-module-manifest-contract.md) — the field list. Names in that file are the contract.
- [ROADMAP.md](../../ROADMAP.md) item 1 — the loader build. Item 4 is the isolation test and this guide.
- [CONTRIBUTING.md](../../CONTRIBUTING.md) — tests, databases, migrations, and who merges.

## Copy the reference module

The reference module is the fixture contributors copy. It is not in this tree yet. It lands with the manifest loader on branch `cursor/manifest-loader`, at `modules/reference/`.

Until that branch is on `main`, the shape to follow is the [reference module section](../superpowers/specs/2026-12-04-module-manifest-contract.md#reference-module) of the contract: its own `capability`, a short `memory_types` list, `external_inference.uses: no`, and `evaluation.results` empty until a run exists. The benefit line says **not measured yet**.

Do not invent a second manifest shape. `src/hermes_memory/plugin.yaml` is the Hermes plugin entry. It is not a memory-module manifest. `load_manifest()` in `src/hermes_memory/librarian_install.py` still returns an empty `Sprint0Manifest`. The loader does not read a module file yet. That is the parallel PR's job.

## Do not edit the core to special-case the module

A module brings its own directory, its own manifest entry, its own tables, its own migration, and its own tests. It does not add a branch inside `provider.py`, `store.py`, or the default prefetch path.

Leave these defaults alone unless the module's own benchmark file says otherwise, and even then the flip is a separate commit:

- `retrieval_mode: vector`
- `extract_mode: rules_only`
- `work_capture: false`
- `ManifestModule.enabled` default `False`

`enabled` is the module flag. It defaults off (`src/hermes_memory/librarian_install.py`, `ManifestModule`). New behavior merges dark. Turning the flag on is not part of the pull request that adds the module. If the manifest loader renames that field, the loader PR updates this paragraph.

`lifecycle.disable` keeps stored conversations. `lifecycle.remove` drops only that module's rows. One owner's delete still does not remove another owner's rows. The test that locks this is `tests/integration/test_owner_delete_isolation.py`.

## What the module is allowed to store

Derived rows point at the evidence they came from (span id, turn id, file path, or hash). That is the contract's `provenance` field.

Shadow and derived tables do not store raw text. `retrieval_shadow` stores a 16-byte `query_key`, not the query (`sql/migrations/V20__retrieval_shadow.sql`). `work_event` stores a bounded `summary` and a `content_hash`, not the raw tool output (`sql/migrations/V23__work_memory.sql`). A new table follows that rule: a short summary plus a hash, and the source ids.

`resources` and `data_exposure` are declared in the manifest. If they are not measured, write **not measured yet**. Do not put a guessed RAM or VRAM figure in code. The installer and the visualizer, when they read the manifest, show that text.

## Migration

Schema for the module is the next free `V` number. On this tree the highest file in `sql/migrations/` is `V24`. `V4` and `V5` were never used; do not fill those holes. Re-check `ls sql/migrations/V*.sql` at merge, because another pull request may have taken the next number. The file is idempotent (`IF NOT EXISTS`, advisory locks, `CREATE OR REPLACE`). `sql/init/` is first-boot compose only.

## Tests

Write the failing test first, then the module. Run it on the CI service database `hermes_test`, or on a database whose name is an `*_eval` database. Do not point it at port `5450` or port `5452`, and do not write `hermes_memory_installed`.

```bash
export PGPASSWORD="$HERMES_PG_PASSWORD"
pytest tests/property -q
pytest tests/integration -q -m integration --override-ini="addopts=" --migrate \
  --dsn "postgres://hermes:{pg_password}@127.0.0.1:5432/hermes_test"
```

The integration command needs the AGE + pgvector server from `docker/Dockerfile` on a port that is not 5450 or 5452. [CONTRIBUTING.md](../../CONTRIBUTING.md) has the `docker run` line. `{pg_password}` is filled from `HERMES_PG_PASSWORD` before the test client connects. `PGPASSWORD` is that same value for `psql`. Do not print either one, and do not commit them.

An owner-scoped module includes a test that a second owner's delete leaves the first owner's rows. Cover the rows the module writes, not only `conversations`.

## Eval and accessibility

Accuracy stays in [docs/evals/README.md](../evals/README.md). Accessibility and efficiency are the plan in [docs/evals/accessibility-and-efficiency.md](../evals/accessibility-and-efficiency.md). Every metric there is **not measured yet** until a file under `docs/evals/` records a run.

Run the current harness only against an `*_eval` database. `scripts/eval_memory.py` refuses port 5450, and it refuses a database name that does not match `_eval` at a word boundary or `hermes_release_gate_`. The name `hermes_memory_eval` matches. The name `hermes_memory_eval_longmemeval_500` does not, because `_` is a word character. Do not point the harness at port 5452 either. That port is the installed database. The script does not yet refuse it; you still do not use it.

```bash
export PGPASSWORD="$HERMES_PG_PASSWORD"
python scripts/eval_memory.py \
  --dsn "postgres://hermes:{pg_password}@127.0.0.1:5432/hermes_memory_eval" \
  --json
```

The harness fills `{pg_password}` from `HERMES_PG_PASSWORD` before it connects. Do not put the password on the command line.

Create `hermes_memory_eval` on that same throwaway server. Do not create it on the installed instance.

The JSON reports recall, leakage, prefetch `latency_ms`, and `ingest.turns_per_s`. It does not report LLM calls, cost, peak RAM, peak VRAM, CPU-only, offline, bytes that left the machine, or a per-module accuracy gain. Those rows stay **not measured yet**. Commit the JSON under `docs/evals/` and cite that file. Do not paste raw turn text into the report. Do not type a number into the plan page that the JSON does not contain.

Measure the baseline first (the configuration in the accessibility plan: vector retrieval, rules only, in-process embeddings, every optional module off). Then one module on, the others off. The gain is that run minus the baseline. Name which of the three reference machines ran. A machine that did not run stays **not measured yet**.

The flag stays off until that file shows no named category regressed. The flip is its own commit.

## Pull request

Open a pull request. Ray merges it. Do not push to `main` on `rubyrayjuntos/hermes-memory`, and do not move tags. The module's default stays off in that pull request.
