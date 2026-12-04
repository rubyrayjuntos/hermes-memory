# Releasing

`scripts/release_check.py` is the gate that used to be done by hand for `v1.0.2`. It does not create a tag. Ray pushes the tag after the pre-tag run is clean, and he merges the change that edits the gate.

## Before the tag

On the commit you intend to release, run the **Release check** workflow (`workflow_dispatch`) with the version (`1.2.3` or `v1.2.3`). That workflow runs:

```bash
python scripts/release_check.py --mode pre-tag --version <version> --commit <sha>
```

`pre-tag` refuses when `v<version>` already exists. The workflow does not create a tag, and it does not publish a GitHub Release.

The same command is safe locally. It reads check runs from GitHub (the `gh` login or `GITHUB_TOKEN`) and never prints the token.

## What has to be true

- The version sites in `VERSION_SITES` equal the tag minus the leading `v`. Historical text stays put: `--previous-tag` in `.github/workflows/ci.yml`, older `CHANGELOG.md` sections, and the "What v1.0.1 already does" example in `docs/superpowers/specs/2026-12-04-module-manifest-contract.md`.
- The `## [<version>]` changelog section names every pull request merged since the previous semver tag, except the pull request whose merge or squash commit is exactly the commit being released. The script prints that exemption. `--exclude-pr` is the explicit list for any other omission, repeatable or comma-separated.
- These check runs are green on that commit: `ruff + mypy`, `property tests (py3.11)`, `property tests (py3.12)`, `integration (pgvector service)`, `wheel (clean venv)`, `schema (fresh AGE)`, `release gate (static)`. The GitHub Release job and the nightly ollama e2e are not gates.
- `pytest tests/test_release_wording.py` passes.
- The README names `hermes-memory-install` as the front door, and the pip pin is `git+https://github.com/rubyrayjuntos/hermes-memory@v<version>`.
- Defaults in `DEFAULTS` still match `src/hermes_memory/config.py`, `desktop-plugins/graph-explorer/plugin.js`, and `src/hermes_memory/graph_explorer_page.py`. Changing a default means editing that table in the same change.

The checklist for a sprint is `.github/ISSUE_TEMPLATE/sprint-release-checklist.md`.

## The tag push

A push of a `v*` tag runs `.github/workflows/ci.yml`. The `release` job runs the script in `tag-push` mode before it publishes:

```bash
python scripts/release_check.py \
  --mode tag-push \
  --version "$GITHUB_REF_NAME" \
  --commit "$GITHUB_SHA" \
  --tag-before "${{ github.event.before }}"
```

A non-zero exit skips the GitHub Release step. `tag-push` checks that the tag points at this commit. `--tag-before` is the previous target from the push event; forty zeros means the tag is new, and any other sha means the tag was moved and the publish is refused.

Tag protection (a ruleset on `v*`, under Settings > Rules > Rulesets) is a repository setting. The checklist asks Ray to confirm it. This script cannot turn that setting on.
