# Librarian install front door (Sprint 0, v1.0.2)

Date: 2026-12-03. Lane 0a from `ROADMAP.md` on `cursor/gap-area-specs-cfd8`.

**Update:** `hermes-memory-install` is the only front door. It runs the
existing database setup, then `install_plugin_skill_config` (venv, setup
skill, `skills.external_dirs`). `hermes-memory-uninstall` is the mirror:
`--force` deletes the database volume, `--force --keep-db` keeps it, and
both remove the venv and skill wiring. `hermes-librarian-install` and
`hermes-librarian-uninstall` are aliases. The sections below describe the
original split; the commands above are what the code does.

## What already exists

`hermes-memory-install` (`src/hermes_memory/install_cli.py`) pins a git
tree, copies the plugin, and owns `hermes_memory_installed` on
`127.0.0.1:5452`. `AGENTS.md` keeps that contract: no symlink onto a
clone, no `pip install -e` of the working tree, and no default onto
`:5450` / `hermes_memory`. `hermes-memory-uninstall` removes an
installation recorded by that command. `scripts/release_gate.py` drives
that pair against a disposable database and already refuses ports 5450
and 5452.

This lane does not change those commands. A new user who only wants the
wheel in its own environment must not be sent through the 5452 owner.

## Commands

Two console scripts:

- `hermes-librarian-install`
- `hermes-librarian-uninstall`

Both print a short banner: "The Hermes Librarian" and "hybrid-age memory
for Hermes Agent". Help text uses the same names.

Hermes home is `HERMES_HOME` when that variable is set, otherwise
`~/.hermes`. Tests pass the home directory in; they do not read a
production home.

Install root is `<hermes home>/hermes-memory/`. The dedicated virtual
environment is `<install root>/venv`. The state file is
`<install root>/install.json`. That file is not
`hermes-memory-install.json`.

## Wheel into its own environment

The install creates the venv with `python -m venv`, then installs with
that environment's interpreter:

```text
<venv>/bin/python -m pip install --require-virtualenv --disable-pip-version-check <wheel>
```

`<wheel>` is the path given by `--wheel`. The command is non-editable.
It does not pass `--no-deps`: pip installs the dependencies declared by
the wheel (`Requires-Dist`), including `fastembed`. `fastembed` has no
apt package. The argv never contains `apt`, `apt-get`, or
`--break-system-packages`. There is no flag that adds pip arguments.

`--require-virtualenv` makes pip exit if the interpreter is not a
virtual environment.

Without `--wheel` the command exits 2 and tells the user to pass a
wheel. It does not clone, does not `pip install -e`, and does not pick
a wheel from `HYBRID_AGE_DSN` or from a package index. Pip may still
download the wheel's declared dependencies through the user's normal
pip configuration. That is how `fastembed` arrives. The test that
installs a tiny wheel sets `PIP_NO_INDEX` and `PIP_FIND_LINKS` itself.

## Options, each with a choice

The banner states that the venv and the wheel's declared dependencies
are not optional, and why: the system interpreter must stay untouched,
and `fastembed` is a Python dependency.

Four options follow. Each one is printed with a plain explanation, what
is good and bad about yes, and what is good and bad about no. `--yes`
picks the defaults below and still prints that text with the choice it
made. On a terminal, each option without an explicit flag is asked.
Without a terminal and without `--yes` or an explicit flag, the command
exits 2 and does not write anything.

| Key | Flags | `--yes` default |
|---|---|---|
| `skill` | `--skill` / `--no-skill` | yes |
| `external_dirs` | `--external-dirs` / `--no-external-dirs` | yes |
| `provider` | `--provider` / `--no-provider` | no |
| `database` | see below | no |

`skill` copies `skills/librarian-setup/SKILL.md` into
`<hermes home>/skills/librarian-setup/SKILL.md`. The bytes match the
copy in this build (checkout path, otherwise
`hermes_memory/_bundle/skills/librarian-setup/SKILL.md`). Yes replaces
an existing file at that path. No leaves the Hermes skills folder
alone.

`external_dirs` also copies that `SKILL.md` to
`<install root>/skills/librarian-setup/SKILL.md` and adds
`<install root>/skills` to `skills.external_dirs` in
`<hermes home>/config.yaml`. Hermes scans each entry for skill
directories; the entry is the parent of `librarian-setup`, which is the
directory `get_external_skills_dirs` in Hermes Agent reads. Other
entries already in the list stay. A single string value is kept as the
first list entry, then the Librarian path is appended. The same path is
not added twice. Install root is mode `0700`. `install.json` is mode
`0600`.
No leaves `config.yaml` unchanged. A skill of the same name already
under `<hermes home>/skills/` is the one Hermes prefers; the option
text says that.

`provider` sets `memory.provider` to `hybrid-age` and remembers the
previous value. It does not write `hybrid_age:`, does not write
`HYBRID_AGE_DSN`, and does not write a password. Yes means the next
Hermes session is pointed at this provider before any database exists,
so recall cannot start. No leaves the current provider in place. The
default is no for that reason.

`database` records a target the user typed. It does not open a socket,
does not create a database, does not run migrations, and does not store
a password. The environment variable `HYBRID_AGE_DSN` is not read.
`--yes` does not invent a database.

An explicit target is either:

- `--dsn`, a single `postgres://` or `postgresql://` URI, or
- all four of `--database-host`, `--database-port`, `--database-name`,
  and `--database-user`.

One form only. A partial set of the four flags is a refusal. The URI
must carry a user, a host, a port, and a database name, with no query
and no fragment. The host must be `127.0.0.1`, `localhost`, or `::1`.
A password in the URI is discarded and never printed, logged, or
written to `install.json`. Messages name the variables
`HERMES_PG_PASSWORD` and `HYBRID_AGE_DSN` when they need to tell the
user where a secret would go. They do not print a secret.

Ports 5450 and 5452 are refused even when the user typed them. The
refusal names the port and does not echo the URI. Any other missing or
non-explicit target is refused. The check is
`require_explicit_database`. Nothing in this command connects, so the
check is the gate a later caller has to pass.

## Manifest seam

`load_manifest()` returns `Sprint0Manifest`. Its `modules()` is an empty
tuple. `install.json` records `manifest_modules` as a list of names.
Sprint 0 does not import a module, does not run its migration, and does
not flip a flag.

Sprint 1 replaces `load_manifest` only. A caller that wants a connection
calls `require_explicit_database` first. `open_database` is the plug-in
point: in Sprint 0 it raises `InstallError` after that check and does
not open a socket. This command never calls `open_database`.

## State file

`install.json` is mode `0600`, schema version 1, and holds:

- `product`: `hermes-librarian`
- `venv`, `skill_source_copied` (the install-root skill dir or null),
  `local_skill_dir` (the Hermes skills copy or null)
- `external_dirs_entry` or null
- `provider_activated` and `previous_provider` (null when the key was
  absent)
- `database`: null, or `host`, `port`, `name`, `user` — no password
- `manifest_modules`: list of names
- `wheel`: the wheel path as given
- `status`: `installing` or `complete`

No DSN string. No env values.

## Uninstall

`hermes-librarian-uninstall` reads only this state file. It does not
read `hermes-memory-install.json`, does not run Compose, does not call
`dropdb`, and does not call `open_database`.

A recorded path is deleted only when its resolved path is the exact
owned path below and is not a symlink. Any other recorded path makes
the file unusable: the command exits 2 and deletes nothing. Null paths
are the options the user declined.

- venv: `<install root>/venv`
- install-root skill: `<install root>/skills/librarian-setup`
- local skill: `<hermes home>/skills/librarian-setup`, and only if this
  install recorded it

It removes `external_dirs_entry` from the list and leaves every other
entry. If `provider_activated` is true, it restores `previous_provider`
(or removes `memory.provider` when the previous value was null). It
does not remove an unrelated `hybrid_age:` block.

A recorded database is reported as not dropped, as `host:port/name`.
If that port is 5450 or 5452, the message says the port is refused and
that no connection was opened. The venv and skill files are still
removed. There is no `--drop-database` flag.

Without a terminal, `--force` is required, matching the spirit of the
existing uninstall command. `--force` skips the question. The question
names the paths and states that no database will be dropped.

A missing state file exits 2. A malformed file exits 2 and deletes
nothing.

## Out of scope

- Editing `hermes-memory-install`, `hermes-memory-uninstall`, or
  `scripts/release_gate.py`.
- Docker, migrations, embedder warm-up, gateway restart, and verify.
- Writing `.env` or any secret.
- The Sprint 1 manifest, doctor, or module flags beyond the seam above.
- The Sprint 0 docs pass, CI jobs, visualizer, and prefetch warm-up.
- Version bump. The changelog note lives under `## [Unreleased]`.

## Tests

Unit tests cover the option text, the pip argv, both forbidden ports,
a database that arrives only from the environment, a partial database
choice, an explicit allowed target whose password is absent from the
state file, `--yes` leaving the database unset, `external_dirs`
wiring and preservation, uninstall path limits, the manifest seam, and
that no runner command is `dropdb`, `psql`, `docker`, or `apt`.

One test creates a real venv and installs a tiny local wheel whose
`Requires-Dist` names a second tiny wheel. Pip is pointed at that
directory with `PIP_NO_INDEX` and `PIP_FIND_LINKS` in the test's
environment only. The dependency imports from the venv interpreter and
not from the interpreter that ran the test. No network and no database.

The full unit suite is `pytest -m "not integration"`. This lane does
not start Postgres and does not connect to 5450 or 5452.
