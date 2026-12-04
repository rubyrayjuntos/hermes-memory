# Contributing to hermes-memory

Thanks for your interest in contributing.

## Start here

The public plan is [`ROADMAP.md`](ROADMAP.md). The principles are [`PRINCIPLES.md`](PRINCIPLES.md). Read both, then the sprint table, and take an item that is not blocked. Open a pull request. The maintainer merges.

The extension contract is the [module manifest](docs/superpowers/specs/2026-12-04-module-manifest-contract.md). Copy [`modules/reference`](modules/reference/README.md) instead of editing the core. Every module has `enabled: false` until its own benchmark says otherwise. The loader refuses an unknown field. Do not invent resource or data-exposure numbers; write `not measured yet`. Module install and the doctor run only on a throwaway `*_eval` database. Ports 5450 and 5452 are refused.

Design talk belongs in [GitHub Discussions](https://github.com/rubyrayjuntos/hermes-memory/discussions). Bugs and tasks belong in issues. That is the channel for now. RFCs come later, once there are contributors. There is no governance board. The [readiness rule](ROADMAP.md#readiness) says when this project actively invites module authors. Writing a doc or opening an issue is not that invitation.

Use the labels that already exist on the repository:

- `good first issue` — a bounded first change
- `help wanted` — a change that needs a contributor

[`ROADMAP.md`](ROADMAP.md) also recommends the names `good-first-issue` and `help-wanted`. Those hyphenated labels are not on the repository today. The labels that exist are `good first issue` and `help wanted`. Do not file a second roadmap. `ROADMAP.md` is on `main`.

The module flag is `enabled` in the module manifest, default `false`. Tests that migrate a module use a throwaway `*_eval` database and do not connect to port 5450 or 5452. Owner-isolation is a separate Sprint 1 item.

## First contribution (external)

1. Fork and clone; create a branch from `main`.
2. `cp .env.example .env`, set `HERMES_PG_PASSWORD`, `docker compose up -d`, `pip install -e '.[dev]'`, `hermes-memory-install --yes`.
3. Property tests must pass: `pytest tests/property -q`. Integration tests need the compose stack.
4. Open a PR against `main`. Do not put secrets in issues or PRs — see [SECURITY.md](SECURITY.md).

Maintainers still use short-lived `wip/<task>` branches that are deleted after squash-merge.

## Development Setup

```bash
git clone https://github.com/rubyrayjuntos/hermes-memory.git
cd hermes-memory
cp .env.example .env          # set HERMES_PG_PASSWORD
docker compose up -d          # integration tests need this stack
pip install -e '.[dev]'
hermes-memory-install --yes   # plugin install: database, then plugin, skill, and config
```

## Branch flow

Work is claimed on **GitHub issues** (and Project board if used).
[`docs/plans/board.md`](docs/plans/board.md) is **sprint scratch**, not the
release gate. Binding Open/Met: [`RELEASE_CRITERIA.md`](RELEASE_CRITERIA.md).
Pane / user-facing PRs need a [`DEFINITION_OF_DONE.md`](DEFINITION_OF_DONE.md)
level-6 artifact, not a sentence.

- Maintainers: short-lived `wip/<task>` deleted after merge, or work on `main`
  when the owner asks for trunk-only.
- Name the criteria row in the PR (`closes D-MVP-5`, `OC-MVP-4 still Open`).
- Interface sketches in [`docs/plans/v0.1.md`](docs/plans/v0.1.md) §3 are
  historical; live contracts are the code + `HERMES_MEMORY_SPEC.md` §2–4.

Merged branches are removed by the weekly
[`branch-cleanup`](.github/workflows/branch-cleanup.yml) workflow (Mondays
09:00 UTC) after the pull request merges. `wip/*` is exempt, along with
`release/*`, `gh-pages`, protected branches, and any branch that still has an
open pull request. A scheduled run only reports. Deletion runs when someone
starts the workflow manually with **delete** enabled, or when the repository
variable `BRANCH_CLEANUP_DELETE` is `true`. That variable starts unset.

Enable **Settings → General → Pull Requests → Automatically delete head branches**
so GitHub removes the head branch at merge time. The weekly job is the backstop
for squash merges and for branches that setting leaves behind.

## Running Tests

```bash
pytest tests/property -q       # pure-function property tests (P1–P8); no DB needed — must pass
pytest -q                      # default addopts already exclude integration
pytest tests/integration -q -m integration --override-ini="addopts="   # requires docker compose stack up
hermes-memory-verify           # end-to-end pipeline smoke check; exit non-zero = fail
```

**Requirements for a PR:** the property suite must pass. Integration tests and
`verify.py` require a running `docker compose` stack (`HERMES_PG_PASSWORD` set).
If the development database rejects that password, use a throwaway Postgres container
and pass its `hermes_test` DSN with `--dsn`; do not change credentials on a shared DB.

## Migration / DDL rules

Schema changes follow [plan §3.3](docs/plans/v0.1.md):

- Every Cypher statement inside a SAVEPOINT; failed statements roll back to the
  savepoint, never poison the transaction.
- AGE 1.6 lacks `ON CREATE SET` / `ON MATCH SET` — use MERGE-then-SET
  (`MERGE ... RETURN v;` then `SET v += {props}`), keeping the merge key out of
  the SET map.
- Batch MERGEs (≥50/txn).
- Vertex IDs crossing into JS/UI must be stringified (bigint precision).
- New DDL is `sql/migrations/V*.sql` (idempotent: `IF NOT EXISTS`, advisory
  locks, `CREATE OR REPLACE`). `sql/init/` is first-boot compose only — do not
  put live schema there. Build HNSW indexes after bulk load, not before.

## Project Structure

| Path | Purpose |
|------|---------|
| `src/hermes_memory/provider.py` | `HybridAgeMemoryProvider` (Hermes `MemoryProvider` ABC) |
| `src/hermes_memory/config.py` | Config resolution: yaml > env > defaults |
| `src/hermes_memory/config_schema.py` | Powers `hermes memory setup hybrid-age` |
| `src/hermes_memory/embed.py` | Embedding backend (in-process fastembed default; optional OpenAI-compatible HTTP, 768-dim) |
| `src/hermes_memory/store.py` | SQL/Cypher data access (savepoints mandatory) |
| `src/hermes_memory/ingest.py` | Doc/codebase indexing CLI |
| `src/hermes_memory/verify.py` | Pipeline smoke-check CLI |
| `docker/Dockerfile`, `docker-compose.yml` | AGE PG17 1.6 + pgvector stack on 127.0.0.1:5450 |
| `sql/migrations/V*.sql` | Live schema (idempotent); provider/ingest/pane apply then `require_schema_head` |
| `sql/init/*.sql` | First-boot compose only (extensions, base schema, indexes) |
| `legacy/scripts/graph_*.py` | v0.2-scope extraction prototypes — not shipped |
| `docs/` | Map in [`docs/README.md`](docs/README.md). Spec, pane interaction, CORRECTIONS, AGE quirks. `plans/` is scratch; `reports/` is evidence. `architecture.md` is retired. |

## Keeping your local in sync (trunk-based — please read before you start)

`main` is the **only durable branch**. Every `wip/<card-id>` is a disposable scratch checkout that is deleted the day its PR squash-merges. Nothing lives long outside `main`.

```bash
# run before you start AND before you stop — always
git fetch --prune && git status && git worktree list && git branch -vv

# make pulls auto-sync and auto-prune (one-time)
git config --global fetch.prune true
git config --global pull.rebase true
git config --global branch.autoSetupMerge simple
```

**Maintainers (push to `origin` directly):**

```bash
# after any PR merges — yours or anyone else's — fast-forward local trunk
git checkout main && git pull --ff-only origin main
# then delete the disposable branch (local + remote were scratch)
git branch -d wip/my-fix 2>/dev/null || git branch -D wip/my-fix
git push origin --delete wip/my-fix 2>/dev/null || true
git fetch --prune
```

**External contributors (fork workflow — required for OSS):**

```bash
# once
gh repo fork rubyrayjuntos/hermes-memory --clone
git remote add upstream https://github.com/rubyrayjuntos/hermes-memory.git 2>/dev/null || git remote set-url upstream https://github.com/rubyrayjuntos/hermes-memory.git

# every time before you branch
git fetch --all --prune
git checkout main && git pull --ff-only upstream main && git push origin main
git checkout -b fix/my-thing

# when upstream PRs merge, your local is stale until you sync
gh repo sync              # or: git fetch upstream && git checkout main && git reset --hard upstream/main
```

Branch protection requires `main` to be up to date before merge, so CI will warn `branch out of date` until you pull. If you are behind, rebase: `git fetch upstream && git rebase upstream/main`.

## Pull Requests

1. Fork the repo (or claim a board card)
2. Create a `wip/<card-id>` or feature branch — never push `stash/*`, `local-sync/*`, or snapshot branches
3. Commit your changes (card prefix, e.g. `C4: ...`)
4. Ensure the property suite passes (and integration tests if you touched store/ingest)
5. Open a PR — fill out the template; when it squash-merges, delete the branch the same day (see above)

## Code Style

- Python 3.11+
- Type hints preferred
- Keep the write path non-blocking (queue + background task)
- Never block the agent loop

## Known Limitations

- Pattern-based extraction (`legacy/scripts/graph_extractor.py`) misses entities
  that don't match regex — and is v0.2 scope anyway.
- AGE has no `ON CREATE SET` / `ON MATCH SET` — use MERGE-then-SET.
- `interval '%s hours'` silently becomes 1 hour in psycopg — use `%s * interval '1 hour'`.

See [docs/age-quirks.md](docs/age-quirks.md) for the full list of AGE gotchas.

## License

By contributing, you agree your contributions will be licensed under MIT.
