# Free release CI — design

**Status:** implemented with this change. Sprint 0 (v1.0.2) free-CI lane.

**Brief:** `ROADMAP.md` on `cursor/gap-area-specs-cfd8` (PR #130), section "Release engineering / CI-CD", audit date 2026-12-03. This spec covers only the free gaps that spec lists for Sprint 0. It does not change an Open/Met row in `RELEASE_CRITERIA.md`.

## Problem

`.github/workflows/ci.yml` installs with `pip install -e ".[dev]"`, migrates inside the long integration pytest job, and publishes a GitHub Release with notes and no wheel. `scripts/release_gate.py` is not a job. `.github/workflows/librarian-health.yml` migrates against `pgvector/pgvector:pg17`, which does not ship Apache AGE. `sql/migrations/V1__vector_age.sql` starts with `CREATE EXTENSION age`, so that health job never reaches a migrated `memory_entries`.

## What this change adds

All of it is runner time. No model API, no embed call, no `~30`-question smoke (that harness is Sprint 1).

| Job name (check context `CI / <name>`) | What it checks | When |
|---|---|---|
| `wheel (clean venv)` | `python -m build --wheel` in a venv whose only extra is `build`, then `pip install` of that wheel in a second, empty venv. Import resolves from `site-packages`. Provider registration returns one `HybridAgeMemoryProvider`. Console scripts and the `hybrid-age` entry point are present. The wheel's `build_info.json` has a commit id. On Actions (`CI=true`) a dirty tree fails the job. Uploads `dist/*.whl`. | `pull_request`, push to `main`, tags `v*` |
| `schema (fresh AGE)` | Builds `docker/Dockerfile` (the image `ci.yml` already builds). **Migrations from zero:** empty database `hermes_ci_migrate`, apply `sql/migrations`, assert `age` and `vector`, graph `hermes_knowledge`, `memory_entries`, and `conversations.embed_model` / `embed_dim`, history equals the on-disk versions, second apply adds nothing. **Upgrade and rollback:** database `hermes_ci_upgrade`. Apply migrations from tag `v1.0.1` using that tag's `scripts/migrate.py`. Preflight refuses a dropped or checksum-changed version. Apply the current tree. `pg_dump` / drop / `pg_restore` returns history to the pre-upgrade set. Apply the current tree again. Head checks use each tree's `schema_guard.missing_versions` (forward gaps only). | same triggers |
| `release gate (static)` | `python scripts/release_gate.py` with no `--live` and no `--execute`. | same triggers |
| `GitHub Release` (existing) | After the jobs above plus lint, property, and integration: tag matches `pyproject.toml`, changelog has the version, and the wheel artifact from `wheel (clean venv)` is attached. | tags `v*` only |

The daily cron is unchanged: lint, property, integration, and `nightly ollama e2e`. The new jobs skip the cron so the full unit suite is not run a third time every night. `release gate (static)` already runs that suite; integration runs it again on the cron.

`GitHub Release` must not be a required check on pull requests. It does not run on them, and a skipped required check blocks the merge.

## Rollback, stated as code

There are no down migrations. Rollback is a custom-format dump taken after the `v1.0.1` apply and before the current apply, restored into a recreated database with the server's own `pg_dump` / `pg_restore` (`docker exec` on the rehearsal container). The script then applies the current migrations again, which is the upgrade path a second time.

When `v1.0.1` and the branch contain the same `sql/migrations` bytes, preflight reports no added version and the upgrade apply adds nothing. That is a pass. The job prints the version sets it read. It does not invent a schema delta.

## Librarian health

`librarian-health.yml` builds `docker/Dockerfile` and migrates `hermes_ci_health` on port `5432`. `Store.librarian_health()` only counts `memory_entries`, but those rows are created in the same V1 script that creates the AGE extension, so the stock pgvector image cannot host this smoke. The job stays a seeded empty-database check on the runner. It is not a pull-request check and it is not a required check. It still opens a GitHub issue only when the health step fails. A migration failure fails the job before that issue.

## Safety

- Rehearsal databases must match `hermes_ci_[a-z][a-z0-9_]*`. Ports refused by `scripts/release_gate.py` are refused here by importing that set. Hosts must be loopback. The script prints `host:port/database` and redacts the password.
- The wheel smoke sets `HOME` and `HERMES_HOME` under its work directory and a non-listening `HYBRID_AGE_DSN` before it constructs the provider. It does not connect.
- No workflow reads a model API secret. `secrets.GITHUB_TOKEN` stays the health-issue credential, by that name only.
- Required status checks are a GitHub setting. This change does not turn them on.

## Non-goals

- `scripts/release_gate.py --live --execute` (needs the Hermes CLI and an isolated embed server).
- A paid or stub answer-model smoke, and the Sprint 1 question harness.
- Branch protection, PyPI publish, and editing `ROADMAP.md` (that file is not on `main`).
- Computing "previous tag" from whatever is newest. The workflow passes `v1.0.1`. The next release that should upgrade from `v1.0.2` changes that argument.

## Expected minutes

Each new job's `timeout-minutes` is 30. That is a ceiling, not a duration. Local wall clocks from this machine, each timed on its own, were:

| Step | Local seconds |
|---|---|
| `docker build -f docker/Dockerfile` (base image pull included) | 12.1 |
| `python scripts/ci_wheel_install.py` (`wheel_install_seconds`, dirty tree) | 18.0 |
| same script with `CI=true` on commit `ec16a17` (`dirty=False`) | 16.0 |
| schema container start, from-zero, and upgrade-rollback together | 4.6 |
| from-zero script (`schema_from_zero_seconds`) | 0.6 |
| upgrade-rollback script (`schema_upgrade_rollback_seconds`) | 1.3 |
| `pip install -e ".[dev]"` | 20.3 |
| `python scripts/release_gate.py` | 30.1 |

GitHub-hosted minutes were not measured. This workflow runs those jobs on pull requests, and this branch does not open one.

## Validation note

Local, on this machine, after the scripts existed:

- Wheel script exited 0. It printed `PASS wheel install 1.0.1`, wrote `dist/hermes_memory-1.0.1-py3-none-any.whl`, and printed `wheel_install_seconds=18.0`. That run was a dirty tree (`dirty=True`) with `CI` unset. After commit `ec16a17`, `CI=true python scripts/ci_wheel_install.py` exited 0, printed `dirty=False` and `sha=ec16a173ca4b`, and `wheel_install_seconds=16.0`.
- Schema rehearsals exited 0 against `hermes-memory-postgres:ci` on `127.0.0.1:5432`. From-zero printed `history=22` and `second_apply_added=0`. Upgrade from tag `v1.0.1` printed `added=['none']`, `dropped=['none']`, `changed=['none']`, `newly_applied=['none']`, `restored=22`, `current_head_missing=['none']`, `re-upgrade history=22`. The tag and this tree have the same migration bytes, so the upgrade applied nothing new. That is the result the script measured, not a skipped check. `pg_dump` / `pg_restore` inside the container succeeded.
- `python scripts/release_gate.py` exited 0 in 30.1 seconds. Every static step printed PASS, including pytest, ruff, mypy, the offline wheel, and provider registration. `--live` was not passed.
- Unit tests `tests/test_ci_schema_rehearsal.py` and `tests/test_ci_wheel_install.py`: 10 passed. Ruff passed on the new scripts and those tests.
- A depth-1 file clone ran `git fetch --depth 1 origin refs/tags/v1.0.1:refs/tags/v1.0.1` and the tag resolved. That was not a fetch from GitHub.
- Health steps, not the whole workflow: migrate of `hermes_ci_health` on the same image, then `scripts/librarian_health.py --fail-on-drift`. Exit 0. The JSON was `total_file_backed=0`, `missing_hash=0`, `missing_doc_type=0`, `total_entries=0`, `healthy=true`.

Not run, so not claimed:

- `act`, or any GitHub Actions run.
- `actions/upload-artifact`, `actions/download-artifact`, and `softprops/action-gh-release` attaching the wheel.
- The fetch of `v1.0.1` from `github.com`.
- The health workflow's issue step (the health check did not fail).
- Branch protection. That remains a GitHub setting.
