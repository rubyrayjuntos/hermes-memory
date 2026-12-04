---
name: "Sprint release checklist"
about: "Checks that have to be true before a v* tag. Filling this in does not create the tag."
title: "[release]: "
labels: ""
---

Run `python scripts/release_check.py --mode pre-tag --version <version>` (or the Release check workflow, which does not create a tag) on the commit you intend to tag. It refuses the release unless every box below is true.

## Seven checks

- [ ] Version strings equal the tag minus the leading `v`
- [ ] `CHANGELOG.md` has a `## [<version>]` section naming every pull request merged since the previous tag, except the pull request whose merge or squash commit is the release commit. Any other omission is an explicit `--exclude-pr`
- [ ] Required check runs are green on that commit: `ruff + mypy`, `property tests (py3.11)`, `property tests (py3.12)`, `integration (pgvector service)`, `wheel (clean venv)`, `schema (fresh AGE)`, `release gate (static)`. The GitHub Release job and the nightly ollama e2e are not gates
- [ ] `pytest tests/test_release_wording.py` passes
- [ ] `README.md` names `hermes-memory-install` as the front door, and its pin equals the tag
- [ ] Pre-tag: the `v*` ref does not already exist. Tag push: the ref points at this commit and was not moved
- [ ] Defaults are unchanged unless `DEFAULTS` in `scripts/release_check.py` was edited on purpose: `retrieval_mode` vector, `extract_mode` rules_only, `tiered_injection` true, `GRAPH_EXPLORER_EXPERIMENTAL` false

## Version files

These must all equal the version. Leave historical text alone (`--previous-tag` in `.github/workflows/ci.yml`, older changelog sections, and the "What v1.0.1 already does" example in the manifest contract).

- [ ] `pyproject.toml` `[project].version`
- [ ] `src/hermes_memory/__init__.py` `__version__`
- [ ] `src/hermes_memory/plugin.yaml` `version`
- [ ] `version:` in `skills/librarian/SKILL.md`
- [ ] `version:` in `skills/librarian-setup/SKILL.md`
- [ ] `ui/graph-explorer/package.json`
- [ ] `ui/graph-explorer/package-lock.json` root `version` and `packages[""].version`
- [ ] `README.md` current-tag sentence and the pip pin
- [ ] `RELEASE_CRITERIA.md` sentence naming the package version

## Changelog pull requests

Previous tag:

Pull requests merged since that tag, and where each is named in the changelog:

- 
- 

Excluded with `--exclude-pr` (blank if none):

## Wording

- [ ] `pytest tests/test_release_wording.py`

## README pin

- [ ] `hermes-memory-install` is the front door
- [ ] The pin is `git+https://github.com/rubyrayjuntos/hermes-memory@v<version>`

## Tag protection

- [ ] Ray: protect `v*` tags with a tag ruleset (Settings > Rules > Rulesets)
