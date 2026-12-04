# Contributing to hermes-memory

Thanks for your interest in contributing.

## Start here

The public plan is [`ROADMAP.md`](ROADMAP.md). The principles are [`PRINCIPLES.md`](PRINCIPLES.md). Read both, then the sprint table. A pull request starts from an item that is not blocked. Ray merges it.

The extension contract is the [module manifest](docs/superpowers/specs/2026-12-04-module-manifest-contract.md). Copy [`modules/reference`](modules/reference/README.md) instead of editing the core. Every module has `enabled: false` until its own benchmark says otherwise. The loader refuses an unknown field. Do not invent resource or data-exposure numbers; write `not measured yet`. Module install and the doctor run only on a throwaway `*_eval` database. Ports 5450 and 5452 are refused.

The [readiness rule](ROADMAP.md#readiness) decides when this project actively invites module authors. Writing a doc or opening an issue is not that invitation. This page does not recruit.

Design talk belongs in [GitHub Discussions](https://github.com/rubyrayjuntos/hermes-memory/discussions). Bugs and tasks belong in issues. That is the channel for now. RFCs come later, once there are contributors. There is no governance board.

Do not file a second roadmap. [`ROADMAP.md`](ROADMAP.md) is the plan. Binding Open/Met rows live only in [`RELEASE_CRITERIA.md`](RELEASE_CRITERIA.md). [`docs/plans/board.md`](docs/plans/board.md) is sprint scratch. A pane or other user-facing pull request needs a [`DEFINITION_OF_DONE.md`](DEFINITION_OF_DONE.md) level-6 artifact.

## Principles

The module flag is `enabled` in the module manifest, default `false`. Tests that migrate a module use a throwaway `*_eval` database and do not connect to port 5450 or 5452. Owner-isolation is a separate Sprint 1 item.

1. **Intelligence should be accessible.** Useful memory runs on a machine the person already has.
2. **Computation should be purposeful.** SQL, deterministic code, lexical search, embeddings, and the graph before a general-purpose LLM.
3. **Memory belongs to its owner.** One owner's delete does not remove another owner's rows. `tests/integration/test_owner_delete_isolation.py` locks that.
4. **Intelligence should be inspectable.** A derived row points at its evidence.
5. **Complexity should be optional.** The core answers with every optional module off.
6. **Claims need evidence.** A number without a source file is not a result. Where there is no measurement, write **not measured yet**.
7. **The community has a voice.** Discussions for design. Issues for bugs and tasks.

## Rules for every change

- **Module flag defaults off.** The flag is `enabled` on the manifest entry. `ManifestModule.enabled` defaults to `False` in `src/hermes_memory/librarian_install.py`. New behavior merges dark. Turning it on waits for that module's benchmark file, and the flip is its own commit. If the manifest loader renames the field, that pull request updates this paragraph.
- **`*_eval` for evals. `hermes_test` for integration tests.** Do not use port 5450. Do not write `hermes_memory_installed` on port 5452, and do not point pytest or an eval at it. Do not pass `--reuse-dsn`.
- **Tests first.** Write the failing test, then the change. Property tests need no database: `pytest tests/property -q`.
- **Migrations take the next free V number.** `ls sql/migrations/V*.sql` and add one past the highest file. On this tree the highest file is `V24`, so the next file is `V25` until another pull request takes it. `V4` and `V5` were never used. Do not fill those holes. Re-check the directory at merge. The SQL is idempotent (`IF NOT EXISTS`, advisory locks, `CREATE OR REPLACE`). `sql/init/` is first-boot compose only.
- **No raw text in shadow tables.** A derived or shadow row stores a short summary plus a hash, and the ids it came from. `retrieval_shadow.query_key` is a 16-byte hash, not the query (`sql/migrations/V20__retrieval_shadow.sql`). `work_event` stores `summary` and `content_hash`, not the raw tool output (`sql/migrations/V23__work_memory.sql`). Do not paste turn text into an eval JSON.
- **Ray merges.** Do not push to `main` on `rubyrayjuntos/hermes-memory`. Do not move tags. A red required check blocks merge.

## Local setup

The plugin install and the test server are different databases.

### Plugin install, the front door

`hermes-memory-install` is the install command. From a clone it pins `origin/main` (not the uncommitted tree, and not the old `v0.1.0` tag). It refuses the database on `:5450` / `hermes_memory` unless `--reuse-dsn` is passed. Do not pass that flag. With `--yes` it brings up `127.0.0.1:5452` / `hermes_memory_installed` and writes the Hermes home (`~/.hermes`). Do not hand-edit those files, and do not print the password it stores.

```bash
git clone https://github.com/rubyrayjuntos/hermes-memory.git
cd hermes-memory
python3 -m pip install -e '.[dev]'
hermes-memory-install --yes
```

That install runs the pinned `origin/main`, so it does not load the branch you are editing. The branch under test is the editable install plus pytest, against `hermes_test` below. `--ref HEAD` installs a local commit, and it is still the database on port 5452. Tests do not use that database.

`docker compose up` in this repo publishes port **5450** and database `hermes_memory`. Do not use that port. Do not start that compose file for tests or for an install.

### Test database

The integration job in `.github/workflows/ci.yml` builds `docker/Dockerfile` and starts it as database `hermes_test` on port 5432. Use that shape. The published port must not be 5450 or 5452.

```bash
docker build -t hermes-memory-postgres:ci -f docker/Dockerfile .
docker run -d --name hermes-pg-test \
  -e POSTGRES_USER=hermes \
  -e POSTGRES_PASSWORD="$HERMES_PG_PASSWORD" \
  -e POSTGRES_DB=hermes_test \
  -p 127.0.0.1:5432:5432 \
  hermes-memory-postgres:ci
```

Set `HERMES_PG_PASSWORD` in the environment for that shell. Do not commit it, and do not copy it from `~/.hermes`.

Python 3.11 or newer. Dependencies are in `pyproject.toml`.

## Running tests

```bash
export PGPASSWORD="$HERMES_PG_PASSWORD"
pytest tests/property -q
pytest -q
pytest tests/integration -q -m integration --override-ini="addopts=" --migrate \
  --dsn "postgres://hermes:{pg_password}@127.0.0.1:5432/hermes_test"
```

`{pg_password}` is replaced from `HERMES_PG_PASSWORD` before asyncpg or psycopg connects. The password stays out of the command line. `PGPASSWORD` is the same value for `psql`. Do not echo either one.

`pytest -q` already excludes integration (`addopts` in `pyproject.toml`). Property tests must pass. Integration tests must pass when the change touches store, ingest, migrations, or deletion. `hermes-memory-verify` is the pipeline smoke check. It is not a reason to point at port 5452.

If the password is rejected, use another throwaway `hermes_test` container and pass `--dsn`. Do not change credentials on a shared database.

## Eval harness and accessibility metrics

Accuracy figures that already exist are recorded in [docs/evals/README.md](docs/evals/README.md), each one cited from its JSON. Accessibility and efficiency (LLM calls, cost, RAM, VRAM, CPU-only, offline, latency, throughput, bytes that leave the machine, per-module gain) are specified in [docs/evals/accessibility-and-efficiency.md](docs/evals/accessibility-and-efficiency.md). Those metrics are **not measured yet**. Do not fill them in from memory.

Run the harness on an `*_eval` database on the throwaway server:

```bash
export PGPASSWORD="$HERMES_PG_PASSWORD"
python scripts/eval_memory.py \
  --dsn "postgres://hermes:{pg_password}@127.0.0.1:5432/hermes_memory_eval" \
  --json
```

The harness fills `{pg_password}` from `HERMES_PG_PASSWORD` before it connects. Do not put the password in the command, and do not echo it.

`scripts/eval_memory.py` refuses port 5450. It refuses a database name unless `_eval` sits on a word boundary, or the name contains `hermes_release_gate_`. `hermes_memory_eval` is accepted. `hermes_memory_eval_longmemeval_500` is rejected by that check today, because `_` is a word character. The script does not yet refuse port 5452. Do not use 5452 anyway. Create `hermes_memory_eval` on the throwaway server, not on the installed instance.

The JSON includes prefetch latency (`latency_ms`), ingest throughput (`ingest.turns_per_s`, `ingest.drain_seconds`), recall, and a leakage count. It does not include LLM calls, dollar cost, peak RAM, peak VRAM, a CPU-only pass, an offline pass, bytes sent off the machine, or a per-module accuracy gain. Report those as **not measured yet**.

To report a run: commit the JSON under `docs/evals/`, name the machine from the accessibility plan (or write **not measured yet** for a machine that did not run), and cite the file. Do not paste raw turn text. Measure the baseline configuration in that plan first, then one optional module at a time. The module flag stays off until that file shows no named category regressed.

## Labels

The labels on the repository are `good first issue` and `help wanted`. [`ROADMAP.md`](ROADMAP.md) also mentions `good-first-issue` and `help-wanted`. Those hyphenated names are not labels here. This page does not create labels, milestones, or issues.

`good first issue` fits when all of these are true:

- The change is one file or one test, and a spec or a roadmap item already names the outcome.
- It does not flip a default, add a migration, or change the installer.
- Done is visible from the test, with no write to `hermes_memory_installed` and no use of port 5450 or 5452.

`help wanted` fits a change that already has a spec and is larger than that, and still does not need the installed database or a secret.

Neither label belongs on an issue that asks for a write to the installed database, a change to `~/.hermes`, or a printed credential. Applying a label is a maintainer action. This section does not ask anyone to take an issue.

## Migration and DDL

Beyond the next-free-V rule above:

- Every Cypher statement runs inside a SAVEPOINT. A failed statement rolls back to the savepoint and does not poison the transaction.
- AGE 1.6 has no `ON CREATE SET` / `ON MATCH SET`. MERGE on the key, then `SET`. Keep the merge key out of the SET map.
- Batch MERGEs (at least 50 per transaction).
- Vertex ids that cross into JavaScript are strings (bigint precision).
- Build HNSW indexes after a bulk load, not before.
- Dynamic SQL identifiers go through `psycopg.sql.Identifier`. Do not concatenate identifiers into Cypher or SQL.

## Project structure

| Path | Purpose |
|------|---------|
| `src/hermes_memory/provider.py` | `HybridAgeMemoryProvider` |
| `src/hermes_memory/config.py` | Config resolution: yaml, then env, then defaults |
| `src/hermes_memory/librarian_install.py` | Install front door, including `ManifestModule` |
| `src/hermes_memory/embed.py` | Embeddings. In-process fastembed by default. 768 dimensions. |
| `src/hermes_memory/store.py` | SQL and Cypher. Savepoints on Cypher writes. |
| `src/hermes_memory/ingest.py` | Document and codebase indexing |
| `sql/migrations/V*.sql` | Live schema. Idempotent. |
| `sql/init/` | First-boot compose only. |
| `docker/Dockerfile` | AGE PG17 1.6 plus pgvector. Tests and the installer use this image. |
| `docs/contributing/adding-a-module.md` | How to add a module without editing the core |
| `docs/superpowers/specs/2026-12-04-module-manifest-contract.md` | Manifest field list |
| `modules/reference/` | Reference module. Lands with `cursor/manifest-loader`. Not in this tree yet. |
| `docs/` | Map in [`docs/README.md`](docs/README.md) |

`docker-compose.yml` publishes `127.0.0.1:5450`. That port is out of scope for tests and for the install.

## Branch flow

`main` on `rubyrayjuntos/hermes-memory` is the branch Ray merges into. Contributors do not push it.

Work is claimed on GitHub issues. Name the criteria row in the pull request when the change touches one (`closes D-MVP-5`, or `OC-MVP-4 still Open`). Interface sketches in [`docs/plans/v0.1.md`](docs/plans/v0.1.md) are historical. Live contracts are the code and `HERMES_MEMORY_SPEC.md` §2–4.

Merged branches are removed by the weekly [`branch-cleanup`](.github/workflows/branch-cleanup.yml) workflow (Mondays 09:00 UTC) after the pull request merges. `wip/*` is exempt, along with `release/*`, `gh-pages`, protected branches, and any branch that still has an open pull request. A scheduled run only reports. Deletion runs when someone starts the workflow manually with **delete** enabled, or when the repository variable `BRANCH_CLEANUP_DELETE` is `true`. That variable starts unset.

Enable **Settings → General → Pull Requests → Automatically delete head branches** so GitHub removes the head branch at merge time. The weekly job is the backstop for squash merges and for branches that setting leaves behind.

External contributors use a fork:

```bash
gh repo fork rubyrayjuntos/hermes-memory --clone
git remote add upstream https://github.com/rubyrayjuntos/hermes-memory.git

git fetch --all --prune
git checkout main && git pull --ff-only upstream main
git checkout -b fix/my-thing
```

Push the feature branch to the fork and open a pull request against `upstream` `main`. Updating the fork's own `main` after `git pull upstream` is fine. Pushing that history to `rubyrayjuntos/hermes-memory` `main` is not. `git push origin main` in the fork snippet is the fork, and only after you have checked that `origin` is the fork.

Do not push `stash/*`, `local-sync/*`, or snapshot branches. If the pull request is behind, rebase onto `upstream/main`.

## Pull requests

1. Fork, branch from `main`, write the test first.
2. Property tests pass. Integration tests pass when the change touches the database.
3. Fill in the pull request template. No secrets in the description. See [SECURITY.md](SECURITY.md).
4. Ray merges. The weekly branch cleanup above is what removes a merged head that GitHub left behind.

## Code style

- Python 3.11+
- Type hints preferred
- The write path stays non-blocking (queue plus a background task)
- Do not block the agent loop

## Known limitations

- Pattern extraction in `legacy/scripts/graph_extractor.py` misses entities the regex does not match. That script is not the shipped path.
- AGE has no `ON CREATE SET` / `ON MATCH SET`. Use MERGE, then SET.
- `interval '%s hours'` becomes 1 hour in psycopg. Use `%s * interval '1 hour'`.

See [docs/age-quirks.md](docs/age-quirks.md).

## License

By contributing, you agree your contributions will be licensed under MIT.
