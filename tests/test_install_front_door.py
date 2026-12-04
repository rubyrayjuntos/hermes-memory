"""Single front door: database setup, then plugin, skill, and config."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hermes_memory.install_state import InstallState, install_state_path, write_install_state
from hermes_memory.librarian_install import (
    install_plugin_skill_config,
    main_install,
    main_uninstall,
)
from hermes_memory.uninstall_cli import main as uninstall_main


class Runner:
    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, cmd, env=None):
        self.calls.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 0, "", "")


def test_plugin_skill_config_follows_database_setup_and_is_idempotent(tmp_path, monkeypatch):
    """hermes-memory-install brings the database up, then installs plugin, skill, and config."""
    from hermes_memory import install_cli

    home = tmp_path / "hermes-home"
    monkeypatch.setattr(install_cli, "HERMES_HOME", home)
    monkeypatch.setattr(install_cli, "PLUGIN_DIRS", (home / "plugins" / "hybrid-age",))
    monkeypatch.setattr(install_cli, "CONFIG_PATHS", (home / "config.yaml",))
    for key in ("HYBRID_AGE_DSN", "HYBRID_AGE_EMBED_URL", "HYBRID_AGE_EMBED_MODEL", "HYBRID_AGE_GRAPH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HERMES_PG_PASSWORD", "test-only-install-owned-password")
    monkeypatch.setitem(sys.modules, "hermes_memory.graph_api", SimpleNamespace(
        start_daemon=lambda: None, wait_ready=lambda **kwargs: True,
    ))
    monkeypatch.setattr(install_cli.shutil, "which", lambda cmd, *args, **kwargs: "/usr/bin/docker" if cmd == "docker" else None)
    monkeypatch.setattr(install_cli, "ensure_local_embed_model", lambda model_name: None)
    events: list[str] = []
    real_run = subprocess.run

    def runner(command, **kwargs):
        if command[0] == "git":
            return real_run(command, **kwargs)
        if command[0] == "docker" and "up" in command:
            events.append("database")
        output = "healthy" if command[:2] == ["docker", "inspect"] else ""
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

    monkeypatch.setattr(install_cli.subprocess, "run", runner)

    def front_door(**kwargs):
        events.append("plugin")
        assert kwargs["home"] == home
        return 0

    monkeypatch.setattr("hermes_memory.librarian_install.install_plugin_skill_config", front_door)
    assert install_cli.main(["--yes", "--ref", "HEAD"]) == 0
    assert events == ["database", "plugin"]
    # A second run still does database setup, then the same plugin step, and does not add another kind of step.
    assert install_cli.main(["--yes", "--ref", "HEAD"]) == 0
    assert events == ["database", "plugin", "database", "plugin"]


def test_plugin_skill_config_wires_skill_without_dropping_hybrid_age(tmp_path, capsys):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(
        "hybrid_age:\n  graph: hermes_knowledge\nmemory:\n  provider: hybrid-age\n"
        "skills:\n  external_dirs:\n    - /already/skills\n",
        encoding="utf-8",
    )
    dist = tmp_path / "dist"
    skill = dist / "skills" / "librarian-setup"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: librarian-setup\n---\n\nGuide.\n", encoding="utf-8")
    (dist / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"not-a-real-wheel")
    runner = Runner()
    assert install_plugin_skill_config(home=home, distribution=dist, wheel=wheel, runner=runner) == 0
    assert install_plugin_skill_config(home=home, distribution=dist, wheel=wheel, runner=runner) == 0
    config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    entry = str(home / "hermes-memory" / "skills")
    assert config["skills"]["external_dirs"] == ["/already/skills", entry]
    assert config["hybrid_age"]["graph"] == "hermes_knowledge"
    assert config["memory"]["provider"] == "hybrid-age"
    copied = home / "hermes-memory" / "skills" / "librarian-setup" / "SKILL.md"
    assert copied.read_text(encoding="utf-8") == (skill / "SKILL.md").read_text(encoding="utf-8")
    pip = [call for call in runner.calls if "pip" in call]
    assert len(pip) == 2
    assert "--break-system-packages" not in pip[0]
    assert "--no-deps" not in pip[0]
    assert "-e" not in pip[0]
    assert str(wheel) in pip[0]
    text = capsys.readouterr().out
    assert "fastembed" in text
    assert "--break-system-packages" in text
    assert "Choice: yes" in text


def test_real_venv_installs_declared_dependency(tmp_path, monkeypatch):
    from tests.test_librarian_install import _tiny_wheels

    wheels = tmp_path / "wheels"
    wheel = _tiny_wheels(wheels)
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(wheels))
    monkeypatch.delenv("PIP_INDEX_URL", raising=False)
    home = tmp_path / "home"
    code = install_plugin_skill_config(home=home, wheel=wheel)
    assert code == 0
    venv_python = home / "hermes-memory" / "venv" / "bin" / "python"
    dep = subprocess.run(
        [str(venv_python), "-c", "import tiny_dep; print(tiny_dep.MARKER)"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dep.returncode == 0, dep.stderr
    assert dep.stdout.strip() == "dep"


def test_librarian_commands_are_aliases(monkeypatch, capsys):
    seen: dict[str, list[str] | None] = {}

    def install_main(argv=None):
        seen["install"] = argv
        return 0

    def uninstall_main(argv=None, **kwargs):
        seen["uninstall"] = argv
        return 0

    monkeypatch.setattr("hermes_memory.install_cli.main", install_main)
    monkeypatch.setattr("hermes_memory.uninstall_cli.main", uninstall_main)
    assert main_install(["--yes"]) == 0
    assert seen["install"] == ["--yes"]
    assert main_uninstall(["--force", "--keep-db"]) == 0
    assert seen["uninstall"] == ["--force", "--keep-db"]


def test_alias_help_names_the_real_command(capsys):
    with pytest.raises(SystemExit) as install_help:
        main_install(["--help"])
    with pytest.raises(SystemExit) as uninstall_help:
        main_uninstall(["--help"])
    assert install_help.value.code == 0
    assert uninstall_help.value.code == 0
    out = capsys.readouterr().out
    assert "Alias of hermes-memory-install." in out
    assert "Alias of hermes-memory-uninstall." in out


def _state(tmp_path) -> InstallState:
    return InstallState(
        sha="a" * 40,
        ref="main",
        compose_project="hermes-memory",
        compose_container="hermes-db",
        compose_file=str(tmp_path / "compose.yml"),
        database_host="127.0.0.1",
        database_port=5452,
        database_name="hermes_memory_installed",
        database_user="hermes",
        plugin_dirs=(),
        skill_dirs=(),
        config_paths=(str(tmp_path / "config.yaml"),),
        env_paths=(),
        owned_env_fingerprints={},
        status="complete",
    )


def _front_door_files(home):
    venv = home / "hermes-memory" / "venv"
    venv.mkdir(parents=True)
    (venv / "marker.txt").write_text("owned", encoding="utf-8")
    entry = str(home / "hermes-memory" / "skills")
    (home / "config.yaml").write_text(
        "skills:\n  external_dirs:\n    - /already/skills\n    - " + entry + "\n"
        "memory:\n  provider: hybrid-age\n",
        encoding="utf-8",
    )
    return venv, entry


def test_uninstall_force_removes_volumes_and_front_door(tmp_path):
    home = tmp_path
    venv, entry = _front_door_files(home)
    write_install_state(install_state_path(home), _state(home))
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    assert uninstall_main(["--force"], home=home, runner=runner) == 0
    assert ["docker", "compose", "-p", "hermes-memory", "-f", str(home / "compose.yml"), "down", "--volumes"] in commands
    assert not any(cmd[0] == "dropdb" for cmd in commands)
    assert not venv.exists()
    config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    assert config["skills"]["external_dirs"] == ["/already/skills"]
    assert entry not in config["skills"]["external_dirs"]


def test_uninstall_keep_db_keeps_the_volume_and_removes_front_door(tmp_path):
    home = tmp_path
    venv, _entry = _front_door_files(home)
    write_install_state(install_state_path(home), _state(home))
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    assert uninstall_main(["--force", "--keep-db"], home=home, runner=runner) == 0
    assert ["docker", "compose", "-p", "hermes-memory", "-f", str(home / "compose.yml"), "down"] in commands
    assert not any("--volumes" in cmd for cmd in commands)
    assert not venv.exists()


def test_bundle_without_project_file_still_installs_a_package(tmp_path, monkeypatch):
    """A wheel install's bundle export has no pyproject.toml. That must not count as success with no venv."""
    # scripts/architect tests put ``src`` on sys.path, which exposes an egg-info
    # with the same name and no direct URL. The real install must still be found.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))
    home = tmp_path / "home"
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "skills").mkdir()
    runner = Runner()
    code = install_plugin_skill_config(home=home, distribution=bundle, runner=runner)
    assert code == 0
    pip = [call for call in runner.calls if "pip" in call]
    assert pip, "bundled install produced no pip command"
    spec = pip[0][-1]
    assert spec != str(bundle)
    assert "--break-system-packages" not in pip[0]


def test_missing_installable_package_is_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr("hermes_memory.librarian_install._installed_spec", lambda: None)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    code = install_plugin_skill_config(home=tmp_path / "home", distribution=bundle, runner=Runner())
    assert code != 0


def test_uninstall_rejects_a_symlinked_install_root(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside"
    (outside / "venv").mkdir(parents=True)
    (outside / "venv" / "marker").write_text("keep", encoding="utf-8")
    (home / "hermes-memory").symlink_to(outside, target_is_directory=True)
    write_install_state(install_state_path(home), _state(home))

    def runner(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "", "")

    code = uninstall_main(["--force", "--keep-db"], home=home, runner=runner)
    assert code != 0
    assert (outside / "venv" / "marker").read_text(encoding="utf-8") == "keep"


def test_uninstall_does_not_follow_a_symlinked_venv(tmp_path):
    home = tmp_path
    real = tmp_path / "real-venv"
    real.mkdir()
    (real / "marker").write_text("keep", encoding="utf-8")
    link = home / "hermes-memory" / "venv"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    write_install_state(install_state_path(home), _state(home))

    def runner(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "", "")

    code = uninstall_main(["--force", "--keep-db"], home=home, runner=runner)
    assert code != 0
    assert (real / "marker").is_file()
    assert link.is_symlink()
