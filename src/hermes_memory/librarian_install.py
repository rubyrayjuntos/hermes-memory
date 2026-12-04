"""Plugin, skill, and config install for The Hermes Librarian.

``hermes-memory-install`` is the front door. It brings the database up, then
calls ``install_plugin_skill_config``. ``hermes-memory-uninstall`` removes
that wiring and, unless ``--keep-db`` is set, the database volume.

``hermes-librarian-install`` and ``hermes-librarian-uninstall`` are aliases.
``load_manifest`` reads ``modules/*/manifest.yaml``. ``open_database`` still
refuses to connect.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import unquote, urlparse, urlsplit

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


class ModuleRecord(Protocol):
    name: str
    enabled: bool


class ModuleManifest(Protocol):
    def modules(self) -> tuple[ModuleRecord, ...]: ...


class Sprint0Manifest:
    """Empty stand-in. ``load_manifest`` no longer returns this."""

    def modules(self) -> tuple[ManifestModule, ...]:
        return ()


def load_manifest(root: Path | None = None) -> ModuleManifest:
    """Load ``modules/*/manifest.yaml``. An install with no module directory is empty."""
    from hermes_memory.module_manifest import load_manifest as load_module_manifest

    return load_module_manifest(root)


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


def pip_install_command(python: Path, wheel: Path | str) -> list[str]:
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


def _run(runner: Callable[..., subprocess.CompletedProcess[str]] | None, cmd: list[str], env: dict[str, str]):
    if runner is None:
        return subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    return runner(cmd, env=env)


def _spec_from_direct_url(text: str | None) -> str | None:
    """Turn PEP 440/610 ``direct_url.json`` into a pip requirement. Do not print it."""
    if not text:
        return None
    try:
        info = json.loads(text)
    except ValueError:
        return None
    url = info.get("url") if isinstance(info, dict) else None
    if not isinstance(url, str) or not url:
        return None
    vcs = info.get("vcs_info")
    if isinstance(vcs, dict) and vcs.get("vcs") and vcs.get("commit_id"):
        return f"{vcs['vcs']}+{url}@{vcs['commit_id']}"
    if url.startswith("file:"):
        path = Path(unquote(urlparse(url).path))
        if (path / "pyproject.toml").is_file():
            return str(path)
        return None
    if url.startswith(("https://", "http://")):
        return url
    return None


def _installed_spec() -> str | None:
    """An installable copy of hermes-memory that is already on this machine.

    A bundled ``hermes-memory-install`` has no project tree in its export.
    Several distributions can share the name (an ``egg-info`` next to ``src``
    and the real install). Use the one whose ``direct_url.json`` pip can install.
    The URL is not printed.
    """
    import importlib.metadata as metadata
    for dist in metadata.distributions():
        name = dist.metadata.get("Name") if dist.metadata else None
        if not isinstance(name, str) or name.lower().replace("_", "-") != "hermes-memory":
            continue
        spec = _spec_from_direct_url(dist.read_text("direct_url.json"))
        if spec:
            return spec
    return None


def _package_spec(distribution: Path | None, wheel: Path | None) -> str | None:
    if wheel is not None:
        return str(wheel)
    if distribution is not None and (distribution / "pyproject.toml").is_file():
        return str(distribution)
    return _installed_spec()


def _pinned_skill(distribution: Path | None) -> Path | None:
    if distribution is None:
        return None
    candidate = distribution / "skills" / "librarian-setup" / "SKILL.md"
    if candidate.is_file() and not candidate.is_symlink():
        return candidate
    return None


def _print_manifest_resources() -> None:
    """RAM, VRAM, and what leaves the machine, copied from each module manifest."""
    from hermes_memory.module_manifest import load_manifest as load_module_manifest
    from hermes_memory.module_manifest import render_resource_report

    for module in load_module_manifest().modules():
        print(render_resource_report(module), end="")


def install_plugin_skill_config(
    *,
    home: Path,
    distribution: Path | None = None,
    wheel: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> int:
    """Install the package, setup skill, and Hermes config. The database is already up.

    Idempotent: a second run does not duplicate ``skills.external_dirs`` and does
    not remove an existing ``hybrid_age`` block.
    """
    print(BANNER)
    from hermes_memory.module_manifest import ManifestError

    try:
        _print_manifest_resources()
    except ManifestError as exc:
        print(f"Librarian: {exc}", file=sys.stderr)
        return 2
    for key in ("skill", "external_dirs"):
        option = _option(key)
        print(render_option(option), end="")
        print("Choice: yes")
    env = os.environ.copy()
    spec = _package_spec(distribution, wheel)
    if spec is None:
        print("Librarian: no installable package for the dedicated environment.", file=sys.stderr)
        return 1
    venv = home / "hermes-memory" / "venv"
    created = _run(runner, [sys.executable, "-m", "venv", str(venv)], env)
    if created.returncode != 0:
        print("Librarian: virtual environment failed.", file=sys.stderr)
        return created.returncode
    installed = _run(runner, pip_install_command(venv / "bin" / "python", spec), env)
    if installed.returncode != 0:
        print("Librarian: pip install failed.", file=sys.stderr)
        return installed.returncode
    skill_file = _pinned_skill(distribution)
    if skill_file is not None:
        destination = home / "hermes-memory" / "skills" / "librarian-setup"
        if destination.is_symlink() or (destination / "SKILL.md").is_symlink():
            raise InstallError("refusing to write the skill through a symlink")
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(skill_file, destination / "SKILL.md")
        _add_external_dir(home / "config.yaml", str(home / "hermes-memory" / "skills"))
    return 0


def _assert_not_redirected(home: Path, path: Path) -> None:
    """Refuse a symlink anywhere from ``path`` up through the install root."""
    probe = path
    while True:
        if probe.is_symlink():
            raise InstallError("refusing to remove a path through a symlink")
        if probe == home:
            break
        parent = probe.parent
        if parent == probe:
            break
        probe = parent


def remove_front_door(home: Path) -> None:
    """Remove the venv and skill wiring this installer added. Does not touch a database."""
    root = home / "hermes-memory"
    venv = root / "venv"
    skills = root / "skills"
    _assert_not_redirected(home, venv)
    _assert_not_redirected(home, skills)
    if venv.is_dir():
        shutil.rmtree(venv)
    if skills.exists():
        shutil.rmtree(skills)
    config_path = home / "config.yaml"
    entry = str(skills)
    if config_path.is_symlink():
        raise InstallError("refusing to edit a symlinked Hermes config")
    if config_path.is_file():
        config = _load_config(config_path)
        skills_cfg = config.get("skills")
        if isinstance(skills_cfg, dict) and isinstance(skills_cfg.get("external_dirs"), list):
            skills_cfg["external_dirs"] = [item for item in skills_cfg["external_dirs"] if item != entry]
            _write_config(config_path, config)
    state = root / "install.json"
    if state.is_symlink():
        raise InstallError("refusing to remove a symlinked install record")
    if state.is_file():
        state.unlink()


def _alias_help(argv: list[str] | None, note: str) -> None:
    args = sys.argv[1:] if argv is None else argv
    if any(arg in {"-h", "--help"} for arg in args):
        print(note)


def main_install(argv: list[str] | None = None) -> int:
    """Alias of hermes-memory-install."""
    _alias_help(argv, "Alias of hermes-memory-install.")
    from hermes_memory.install_cli import main
    return main(argv)


def main_uninstall(argv: list[str] | None = None, **kwargs: object) -> int:
    """Alias of hermes-memory-uninstall."""
    _alias_help(argv, "Alias of hermes-memory-uninstall.")
    from hermes_memory.uninstall_cli import main
    return main(argv, **kwargs)


