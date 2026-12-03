"""User-facing install and uninstall for The Hermes Librarian.

This is the Sprint 0 front door. It installs a wheel into a dedicated virtual
environment and records which options the user accepted. It does not connect
to Postgres.

``hermes-memory-install`` still owns the operator database on port 5452.
Sprint 1 replaces ``load_manifest`` and, when it is ready to connect, calls
``require_explicit_database`` before ``open_database``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import unquote, urlsplit

import yaml

FORBIDDEN_PORTS = frozenset({5450, 5452})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_INSTALL_DIR = "hermes-memory"
_STATE_NAME = "install.json"
_STATE_FIELDS = frozenset({
    "schema_version",
    "product",
    "venv",
    "skill_source_copied",
    "local_skill_dir",
    "external_dirs_entry",
    "provider_activated",
    "previous_provider",
    "database",
    "manifest_modules",
    "wheel",
    "status",
})

BANNER = (
    "The Hermes Librarian\n"
    "hybrid-age memory for Hermes Agent\n"
    "\n"
    "This creates a dedicated virtual environment and installs the wheel there.\n"
    "fastembed is a Python package declared by the wheel. It has no apt package.\n"
    "This command never uses apt and never passes --break-system-packages.\n"
)


class InstallError(Exception):
    """A refusal safe to print. It never carries a URI or a password."""


@dataclass(frozen=True)
class DatabaseTarget:
    host: str
    port: int
    name: str
    user: str


@dataclass(frozen=True)
class InstallOption:
    key: str
    title: str
    explanation: str
    yes_pro: str
    yes_con: str
    no_pro: str
    no_con: str
    default: bool


@dataclass(frozen=True)
class ManifestModule:
    name: str
    enabled: bool = False


class ModuleManifest(Protocol):
    def modules(self) -> tuple[ManifestModule, ...]: ...


class Sprint0Manifest:
    """Empty manifest. Sprint 1 replaces ``load_manifest`` with the real loader."""

    def modules(self) -> tuple[ManifestModule, ...]:
        return ()


def load_manifest() -> Sprint0Manifest:
    """Seam for the Sprint 1 manifest. Do not teach this function about modules."""
    return Sprint0Manifest()


INSTALL_OPTIONS: tuple[InstallOption, ...] = (
    InstallOption(
        key="skill",
        title="Copy the setup skill into Hermes",
        explanation=(
            "Hermes reads SKILL.md from its skills folder. This copies the "
            "Librarian setup skill there so a new session can open it."
        ),
        yes_pro=(
            "The skill sits in the folder Hermes reads by default, so you can "
            "ask for setup help without hunting for the file."
        ),
        yes_con="An existing Librarian setup skill in that folder is replaced by this copy.",
        no_pro="The Hermes skills folder is left untouched, including any skill you already edited.",
        no_con="Hermes will not see the setup skill unless you also tell it about the install folder.",
        default=True,
    ),
    InstallOption(
        key="external_dirs",
        title="Tell Hermes where this skill lives",
        explanation=(
            "Hermes setting skills.external_dirs lists extra folders of skills. "
            "This adds the folder that holds the installed librarian-setup SKILL.md."
        ),
        yes_pro=(
            "Hermes can load the skill from the Librarian install folder when it "
            "is not in the default skills folder."
        ),
        yes_con=(
            "A skill of the same name already in the default skills folder wins, "
            "so this entry can look unused."
        ),
        no_pro="The skills list in the Hermes config stays exactly as it is now.",
        no_con="A skill that lives only in the install folder stays invisible to Hermes.",
        default=True,
    ),
    InstallOption(
        key="provider",
        title="Turn on hybrid-age in Hermes config",
        explanation=(
            "This sets memory.provider to hybrid-age. It does not write a database "
            "address and it does not write a password."
        ),
        yes_pro="The next Hermes session is pointed at the hybrid-age memory provider.",
        yes_con=(
            "Without a database you name yourself, the provider cannot recall anything, "
            "and this command will not fill one in."
        ),
        no_pro="Hermes keeps whatever memory provider it is using now.",
        no_con="Chats do not use Librarian memory until you turn hybrid-age on yourself.",
        default=False,
    ),
    InstallOption(
        key="database",
        title="Name a Postgres database",
        explanation=(
            "Memory is stored in a Postgres database you name. This command never "
            "chooses one, never reads HYBRID_AGE_DSN, and refuses ports 5450 and 5452."
        ),
        yes_pro=(
            "The host, port, database name, and user are recorded for a later step. "
            "A password is not stored."
        ),
        yes_con=(
            "Nothing is contacted or migrated. You must type all four values, and "
            "ports 5450 and 5452 are still refused."
        ),
        no_pro="No database is recorded and no database is contacted.",
        no_con="Recall has nowhere to live until you name a database in a later run.",
        default=False,
    ),
)


def render_option(option: InstallOption) -> str:
    return (
        f"{option.title}\n"
        f"\n"
        f"{option.explanation}\n"
        f"\n"
        f"Yes: {option.yes_pro}\n"
        f"Cost of yes: {option.yes_con}\n"
        f"No: {option.no_pro}\n"
        f"Cost of no: {option.no_con}\n"
    )


def require_explicit_database(target: DatabaseTarget) -> None:
    """Reject a target this command must not use. The message names a port only."""
    if type(target.port) is not int or isinstance(target.port, bool) or not 1 <= target.port <= 65535:
        raise InstallError("refusing a database target that is not explicit")
    if target.port in FORBIDDEN_PORTS:
        raise InstallError(f"refusing port {target.port}")
    if target.host not in LOOPBACK_HOSTS:
        raise InstallError("refusing a database host that is not loopback")
    if not _db_token(target.name) or not _db_token(target.user):
        raise InstallError("refusing a database target that is not explicit")


def open_database(target: DatabaseTarget) -> None:
    """Sprint 1 plug-in. Sprint 0 never calls this, and it never opens a socket.

    A later manifest must call ``require_explicit_database`` first, which this
    function does, and then replace the refusal below with a real connection.
    """
    require_explicit_database(target)
    raise InstallError("this installer does not open a database connection")


def parse_database(
    *,
    dsn: str | None,
    host: str | None,
    port: int | None,
    name: str | None,
    user: str | None,
) -> DatabaseTarget | None:
    """Return a target the user typed, or None when every field is absent.

    ``HYBRID_AGE_DSN`` is intentionally unread. A password on a URI is dropped.
    """
    pieces = (host, port, name, user)
    any_piece = any(piece is not None and piece != "" for piece in pieces)
    if dsn and any_piece:
        raise InstallError("pass a URI or the four database fields, not both")
    if not dsn and not any_piece:
        return None
    if not dsn:
        if None in pieces or "" in pieces:
            raise InstallError("a database needs host, port, database name, and user")
        assert host is not None and port is not None and name is not None and user is not None
        target = DatabaseTarget(host, int(port), name, user)
        require_explicit_database(target)
        return target
    return _target_from_uri(dsn)


def pip_install_command(python: Path, wheel: Path) -> list[str]:
    """Install ``wheel`` with the dependencies its metadata declares.

    ``--no-deps`` is absent on purpose: ``fastembed`` has no apt package and
    must come from the wheel. ``--break-system-packages`` is never added.
    """
    return [
        str(python),
        "-m",
        "pip",
        "install",
        "--require-virtualenv",
        "--disable-pip-version-check",
        str(wheel),
    ]


def _option(key: str) -> InstallOption:
    return next(item for item in INSTALL_OPTIONS if item.key == key)


def _db_token(value: str) -> bool:
    if not value or not (value[0].isalpha() or value[0] == "_"):
        return False
    return all(char.isalnum() or char in {"_", "-"} for char in value)


def _target_from_uri(dsn: str) -> DatabaseTarget:
    if any(char.isspace() for char in dsn):
        raise InstallError("refusing a database target that is not explicit")
    try:
        parsed = urlsplit(dsn)
        port = parsed.port
    except ValueError:
        raise InstallError("refusing a database target that is not explicit") from None
    if port in FORBIDDEN_PORTS:
        raise InstallError(f"refusing port {port}")
    database = unquote(parsed.path.removeprefix("/"))
    explicit = (
        parsed.scheme in {"postgres", "postgresql"}
        and parsed.hostname in LOOPBACK_HOSTS
        and port is not None
        and parsed.username
        and database
        and "/" not in database
        and not parsed.query
        and not parsed.fragment
    )
    if not explicit or parsed.username is None or parsed.hostname is None or port is None:
        raise InstallError("refusing a database target that is not explicit")
    target = DatabaseTarget(parsed.hostname, port, database, unquote(parsed.username))
    require_explicit_database(target)
    return target


def _hermes_home(home: Path | None) -> Path:
    if home is not None:
        return Path(home)
    if os.environ.get("HERMES_HOME"):
        return Path(os.environ["HERMES_HOME"]).expanduser()
    return Path.home() / ".hermes"


def _root(home: Path) -> Path:
    return home / _INSTALL_DIR


def _fail(message: str) -> int:
    print(f"Librarian: {message}", file=sys.stderr)
    return 2


def _read_choice(
    option: InstallOption,
    *,
    chosen_yes: bool,
    chosen_no: bool,
    assume_yes: bool,
    isatty: bool,
    input_fn: Callable[[str], str],
) -> bool:
    if chosen_yes and chosen_no:
        raise InstallError(f"pass only one of the {option.key} flags")
    if chosen_yes or chosen_no:
        return chosen_yes
    if assume_yes:
        return option.default
    if not isatty:
        raise InstallError("no terminal to ask; rerun with --yes or pass each option")
    print(render_option(option), end="")
    answer = input_fn(f"{option.title}? [yes/no]: ").strip().lower()
    if answer not in {"yes", "y", "no", "n"}:
        raise InstallError("answer yes or no")
    return answer in {"yes", "y"}


def _prompt_database(input_fn: Callable[[str], str]) -> DatabaseTarget:
    host = input_fn("Host: ").strip()
    port_text = input_fn("Port: ").strip()
    name = input_fn("Database name: ").strip()
    user = input_fn("User: ").strip()
    try:
        port = int(port_text)
    except ValueError:
        raise InstallError("refusing a database target that is not explicit") from None
    target = parse_database(dsn=None, host=host, port=port, name=name, user=user)
    if target is None:
        raise InstallError("a database needs host, port, database name, and user")
    return target


def _database_payload(target: DatabaseTarget | None) -> dict[str, object] | None:
    if target is None:
        return None
    return {"host": target.host, "port": target.port, "name": target.name, "user": target.user}


def _skill_file() -> Path:
    repo = Path(__file__).resolve().parents[2] / "skills" / "librarian-setup" / "SKILL.md"
    bundled = Path(__file__).resolve().parent / "_bundle" / "skills" / "librarian-setup" / "SKILL.md"
    for candidate in (repo, bundled):
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    raise InstallError("setup skill SKILL.md is not in this build")


def _copy_skill(dest_dir: Path) -> None:
    if dest_dir.is_symlink():
        raise InstallError("refusing to write the skill through a symlink")
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / "SKILL.md"
    if target.is_symlink():
        raise InstallError("refusing to write the skill through a symlink")
    shutil.copyfile(_skill_file(), target)


def _load_config(path: Path) -> dict:
    if not path.exists():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise InstallError("Hermes config is not a mapping")
    return loaded


def _write_config(path: Path, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")


def _add_external_dir(path: Path, entry: str) -> None:
    config = _load_config(path)
    skills = config.get("skills")
    if skills is None:
        skills = {}
    if not isinstance(skills, dict):
        raise InstallError("skills config is not a mapping")
    current = skills.get("external_dirs")
    if current is None:
        items: list[str] = []
    elif isinstance(current, str):
        items = [current] if current.strip() else []
    elif isinstance(current, list) and all(isinstance(item, str) for item in current):
        items = list(current)
    else:
        raise InstallError("skills.external_dirs is not a list")
    if entry not in items:
        items.append(entry)
    skills["external_dirs"] = items
    config["skills"] = skills
    _write_config(path, config)


def _set_provider(path: Path) -> str | None:
    config = _load_config(path)
    memory = config.get("memory")
    previous: str | None = None
    if memory is None:
        memory = {}
    elif not isinstance(memory, dict):
        raise InstallError("memory config is not a mapping")
    else:
        raw = memory.get("provider")
        previous = raw if isinstance(raw, str) else None
    memory["provider"] = "hybrid-age"
    config["memory"] = memory
    _write_config(path, config)
    return previous


def _write_state(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd, temporary = tempfile.mkstemp(prefix=".install.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    path.chmod(0o600)


def _default_runner(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)


def _blank_state(root: Path, wheel: Path, modules: list[str], database: DatabaseTarget | None) -> dict:
    return {
        "schema_version": 1,
        "product": "hermes-librarian",
        "venv": str(root / "venv"),
        "skill_source_copied": None,
        "local_skill_dir": None,
        "external_dirs_entry": None,
        "provider_activated": False,
        "previous_provider": None,
        "database": _database_payload(database),
        "manifest_modules": modules,
        "wheel": str(wheel),
        "status": "installing",
    }


def _execute(
    home: Path,
    wheel: Path,
    *,
    skill: bool,
    external_dirs: bool,
    provider: bool,
    database: DatabaseTarget | None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None,
    manifest: ModuleManifest | None,
) -> int:
    root = _root(home)
    modules = [module.name for module in (manifest or load_manifest()).modules()]
    state = _blank_state(root, wheel, modules, database)
    state_path = root / _STATE_NAME
    _write_state(state_path, state)
    run = runner or _default_runner
    env = os.environ.copy()
    created = run([sys.executable, "-m", "venv", str(root / "venv")], env=env)
    if created.returncode != 0:
        print("Librarian: virtual environment failed.", file=sys.stderr)
        return created.returncode
    installed = run(pip_install_command(root / "venv" / "bin" / "python", wheel), env=env)
    if installed.returncode != 0:
        print("Librarian: pip install failed.", file=sys.stderr)
        return installed.returncode
    if skill:
        destination = home / "skills" / "librarian-setup"
        _copy_skill(destination)
        state["local_skill_dir"] = str(destination)
        _write_state(state_path, state)
    if external_dirs:
        destination = root / "skills" / "librarian-setup"
        _copy_skill(destination)
        entry = str(root / "skills")
        _add_external_dir(home / "config.yaml", entry)
        state["skill_source_copied"] = str(destination)
        state["external_dirs_entry"] = entry
        _write_state(state_path, state)
    if provider:
        state["previous_provider"] = _set_provider(home / "config.yaml")
        state["provider_activated"] = True
        _write_state(state_path, state)
    state["status"] = "complete"
    _write_state(state_path, state)
    return 0


def _print_plan(choices: dict[str, bool]) -> None:
    print(BANNER)
    for option in INSTALL_OPTIONS:
        print(render_option(option), end="")
        print(f"Choice: {'yes' if choices[option.key] else 'no'}")


def main_install(
    argv: list[str] | None = None,
    *,
    home: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    manifest: ModuleManifest | None = None,
    input_fn: Callable[[str], str] | None = None,
    isatty: bool | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="hermes-librarian-install",
        description="Install The Hermes Librarian wheel into its own virtual environment.",
    )
    parser.add_argument("--wheel", help="Path to the hermes-memory wheel to install")
    parser.add_argument("--yes", action="store_true", help="Use the recommended choice for every option")
    parser.add_argument("--skill", action="store_true", help="Copy the setup skill into Hermes")
    parser.add_argument("--no-skill", action="store_true", help="Do not copy the setup skill")
    parser.add_argument("--external-dirs", action="store_true", help="Add the skill folder to skills.external_dirs")
    parser.add_argument("--no-external-dirs", action="store_true", help="Do not change skills.external_dirs")
    parser.add_argument("--provider", action="store_true", help="Set memory.provider to hybrid-age")
    parser.add_argument("--no-provider", action="store_true", help="Leave the current memory provider")
    parser.add_argument("--dsn", default=None, help="Explicit loopback Postgres URI. A password is not stored.")
    parser.add_argument("--database-host", default=None)
    parser.add_argument("--database-port", type=int, default=None)
    parser.add_argument("--database-name", default=None)
    parser.add_argument("--database-user", default=None)
    args = parser.parse_args(argv)
    if not args.wheel:
        return _fail("pass --wheel with the path to a wheel.")
    ask = input if input_fn is None else input_fn
    interactive = sys.stdin.isatty() if isatty is None else isatty
    try:
        flags = {
            "skill": (args.skill, args.no_skill),
            "external_dirs": (args.external_dirs, args.no_external_dirs),
            "provider": (args.provider, args.no_provider),
        }
        chosen: dict[str, bool] = {}
        for key in ("skill", "external_dirs", "provider"):
            yes_flag, no_flag = flags[key]
            chosen[key] = _read_choice(
                _option(key),
                chosen_yes=yes_flag,
                chosen_no=no_flag,
                assume_yes=args.yes,
                isatty=interactive,
                input_fn=ask,
            )
        database_bits = (args.database_host, args.database_port, args.database_name, args.database_user)
        if args.dsn or any(bit is not None for bit in database_bits):
            database = parse_database(
                dsn=args.dsn,
                host=args.database_host,
                port=args.database_port,
                name=args.database_name,
                user=args.database_user,
            )
            chosen["database"] = database is not None
        else:
            want_database = _read_choice(
                _option("database"),
                chosen_yes=False,
                chosen_no=False,
                assume_yes=args.yes,
                isatty=interactive,
                input_fn=ask,
            )
            database = _prompt_database(ask) if want_database else None
            chosen["database"] = database is not None
    except InstallError as exc:
        return _fail(str(exc))
    _print_plan(chosen)
    try:
        return _execute(
            _hermes_home(home),
            Path(args.wheel),
            skill=chosen["skill"],
            external_dirs=chosen["external_dirs"],
            provider=chosen["provider"],
            database=database,
            runner=runner,
            manifest=manifest,
        )
    except InstallError as exc:
        return _fail(str(exc))


def _optional_path(value: object, expected: Path) -> Path | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InstallError("installation record is unusable")
    path = Path(value)
    if path != expected or path.is_symlink():
        raise InstallError("installation record is unusable")
    return path


def _load_record(home: Path) -> dict:
    path = _root(home) / _STATE_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise InstallError("no Librarian install record was found") from None
    except UnicodeError:
        raise InstallError("installation record is unusable") from None
    try:
        payload = json.loads(text)
    except ValueError:
        raise InstallError("installation record is unusable") from None
    if not isinstance(payload, dict) or set(payload) != _STATE_FIELDS:
        raise InstallError("installation record is unusable")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        raise InstallError("installation record is unusable")
    if payload["product"] != "hermes-librarian":
        raise InstallError("installation record is unusable")
    if payload["status"] not in {"installing", "complete"}:
        raise InstallError("installation record is unusable")
    if type(payload["provider_activated"]) is not bool:
        raise InstallError("installation record is unusable")
    previous = payload["previous_provider"]
    if previous is not None and not isinstance(previous, str):
        raise InstallError("installation record is unusable")
    if not isinstance(payload["wheel"], str) or not payload["wheel"]:
        raise InstallError("installation record is unusable")
    modules = payload["manifest_modules"]
    if not isinstance(modules, list) or not all(isinstance(item, str) for item in modules):
        raise InstallError("installation record is unusable")
    root = _root(home)
    _optional_path(payload["venv"], root / "venv")
    if not isinstance(payload["venv"], str):
        raise InstallError("installation record is unusable")
    _optional_path(payload["skill_source_copied"], root / "skills" / "librarian-setup")
    _optional_path(payload["local_skill_dir"], home / "skills" / "librarian-setup")
    entry = payload["external_dirs_entry"]
    if entry is not None and entry != str(root / "skills"):
        raise InstallError("installation record is unusable")
    database = payload["database"]
    if database is not None:
        if not isinstance(database, dict) or set(database) != {"host", "port", "name", "user"}:
            raise InstallError("installation record is unusable")
        if (
            not isinstance(database["host"], str)
            or type(database["port"]) is not int
            or not isinstance(database["name"], str)
            or not isinstance(database["user"], str)
        ):
            raise InstallError("installation record is unusable")
    return payload


def _remove_tree(path: Path) -> None:
    if path.is_symlink():
        raise InstallError("installation record is unusable")
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        raise InstallError("installation record is unusable")


def _restore_config(home: Path, record: dict) -> None:
    path = home / "config.yaml"
    if not path.exists():
        if record["provider_activated"] or record["external_dirs_entry"]:
            raise InstallError("installation record is unusable")
        return
    config = _load_config(path)
    entry = record["external_dirs_entry"]
    if entry is not None:
        skills = config.get("skills")
        if not isinstance(skills, dict):
            raise InstallError("installation record is unusable")
        current = skills.get("external_dirs")
        if not isinstance(current, list):
            raise InstallError("installation record is unusable")
        skills["external_dirs"] = [item for item in current if item != entry]
    if record["provider_activated"]:
        memory = config.get("memory")
        if not isinstance(memory, dict):
            raise InstallError("installation record is unusable")
        previous = record["previous_provider"]
        if previous is None:
            memory.pop("provider", None)
        else:
            memory["provider"] = previous
    _write_config(path, config)


def main_uninstall(
    argv: list[str] | None = None,
    *,
    home: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    input_fn: Callable[[str], str] | None = None,
    isatty: bool | None = None,
) -> int:
    """Remove this front door's files. ``runner`` is unused: nothing is shelled out."""
    del runner  # uninstall does not run dropdb, psql, docker, or apt
    parser = argparse.ArgumentParser(
        prog="hermes-librarian-uninstall",
        description="Remove The Hermes Librarian virtual environment and the files this install wrote.",
    )
    parser.add_argument("--force", action="store_true", help="Skip the confirmation question")
    args = parser.parse_args(argv)
    hermes = _hermes_home(home)
    try:
        record = _load_record(hermes)
    except InstallError as exc:
        return _fail(str(exc))
    interactive = sys.stdin.isatty() if isatty is None else isatty
    if not args.force:
        if not interactive:
            return _fail("no terminal to confirm; rerun with --force.")
        ask = input if input_fn is None else input_fn
        answer = ask(
            "Remove the Librarian install? No database will be dropped. [y/N]: "
        ).strip().lower()
        if answer != "y":
            print("Uninstall cancelled. No database was dropped.")
            return 0
    database = record["database"]
    if database is None:
        print("No database was dropped.")
    else:
        print(
            f"Database {database['host']}:{database['port']}/{database['name']} was not dropped."
        )
        if database["port"] in FORBIDDEN_PORTS:
            print(f"Port {database['port']} is refused. No connection was opened.")
        else:
            print("No connection was opened.")
    try:
        _restore_config(hermes, record)
        root = _root(hermes)
        _remove_tree(root / "venv")
        if record["skill_source_copied"] is not None:
            _remove_tree(root / "skills" / "librarian-setup")
            skills_parent = root / "skills"
            if skills_parent.is_dir() and not any(skills_parent.iterdir()):
                skills_parent.rmdir()
        if record["local_skill_dir"] is not None:
            _remove_tree(hermes / "skills" / "librarian-setup")
        (root / _STATE_NAME).unlink()
    except InstallError as exc:
        return _fail(str(exc))
    return 0
