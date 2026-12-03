"""Front door: hermes-librarian-install / hermes-librarian-uninstall.

No connection to Postgres. Forbidden ports appear only as strings the
guard must reject.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from hermes_memory.librarian_install import (
    INSTALL_OPTIONS,
    DatabaseTarget,
    InstallError,
    ManifestModule,
    Sprint0Manifest,
    load_manifest,
    main_install,
    main_uninstall,
    open_database,
    parse_database,
    pip_install_command,
    render_option,
    require_explicit_database,
)

SKILL_REL = Path("skills/librarian-setup/SKILL.md")
PASSWORD_TOKEN = "placeholder"


def _option(key: str):
    return next(item for item in INSTALL_OPTIONS if item.key == key)


def _wheel_bytes(dist_name: str, version: str, packages: dict[str, str], requires: list[str]) -> dict[str, str]:
    info = f"{dist_name}-{version}.dist-info"
    payload = {
        f"{info}/WHEEL": (
            "Wheel-Version: 1.0\n"
            "Generator: hermes-librarian-test\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ),
        f"{info}/METADATA": "\n".join(
            [
                "Metadata-Version: 2.1",
                f"Name: {dist_name.replace('_', '-')}",
                f"Version: {version}",
                *[f"Requires-Dist: {req}" for req in requires],
            ]
        )
        + "\n",
    }
    for module, source in packages.items():
        payload[f"{module}/__init__.py"] = source
    return payload


def _write_wheel(path: Path, dist_name: str, version: str, packages: dict[str, str], requires: list[str]) -> None:
    payload = _wheel_bytes(dist_name, version, packages, requires)
    info = f"{dist_name}-{version}.dist-info"
    lines = []
    for name, text in payload.items():
        data = text.encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        lines.append(f"{name},sha256={digest},{len(data)}")
    record = f"{info}/RECORD"
    lines.append(f"{record},,")
    payload[record] = "\n".join(lines) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in payload.items():
            archive.writestr(name, text)


def _tiny_wheels(directory: Path) -> Path:
    _write_wheel(
        directory / "tiny_dep-0.0.1-py3-none-any.whl",
        "tiny_dep",
        "0.0.1",
        {"tiny_dep": "MARKER = 'dep'\n"},
        [],
    )
    wheel = directory / "tiny_pkg-0.0.1-py3-none-any.whl"
    _write_wheel(wheel, "tiny_pkg", "0.0.1", {"tiny_pkg": "MARKER = 'pkg'\n"}, ["tiny-dep"])
    return wheel


class Runner:
    def __init__(self, pip_code: int = 0, pip_stderr: str = ""):
        self.calls: list[list[str]] = []
        self.pip_code = pip_code
        self.pip_stderr = pip_stderr

    def __call__(self, cmd, env=None):
        self.calls.append(list(cmd))
        code = self.pip_code if "-m" in cmd and "pip" in cmd else 0
        stderr = self.pip_stderr if code else ""
        return subprocess.CompletedProcess(list(cmd), code, "", stderr)


def _state(home: Path) -> dict:
    return json.loads((home / "hermes-memory" / "install.json").read_text(encoding="utf-8"))


def test_each_option_shows_explanation_and_both_sides():
    assert [item.key for item in INSTALL_OPTIONS] == ["skill", "external_dirs", "provider", "database"]
    for item in INSTALL_OPTIONS:
        text = render_option(item)
        for part in (item.explanation, item.yes_pro, item.yes_con, item.no_pro, item.no_con):
            assert len(part) > 20
            assert part in text
        assert item.yes_pro != item.no_pro
    rendered = render_option(_option("database"))
    assert "5450" in rendered and "5452" in rendered


def test_banner_names_the_librarian_and_the_wheel_rule(tmp_path, capsys):
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"not-installed")
    runner = Runner()
    code = main_install(["--yes", "--wheel", str(wheel)], home=tmp_path / "home", runner=runner, isatty=False)
    out = capsys.readouterr().out
    assert code == 0
    assert "The Hermes Librarian" in out
    assert "hybrid-age memory for Hermes Agent" in out
    assert "fastembed" in out
    assert "--break-system-packages" in out
    assert "apt" in out
    for item in INSTALL_OPTIONS:
        assert item.explanation in out
    assert out.count("Choice: yes") == 2
    assert out.count("Choice: no") == 2


def test_pip_command_installs_the_wheel_with_its_declared_dependencies():
    command = pip_install_command(Path("/opt/librarian/venv/bin/python"), Path("/dist/hermes_memory.whl"))
    assert command == [
        "/opt/librarian/venv/bin/python",
        "-m",
        "pip",
        "install",
        "--require-virtualenv",
        "--disable-pip-version-check",
        "/dist/hermes_memory.whl",
    ]
    joined = " ".join(command)
    assert "--break-system-packages" not in joined
    assert "--no-deps" not in joined
    assert "-e" not in command
    assert "apt" not in joined
    assert "apt-get" not in joined


def test_cli_has_no_flag_for_system_packages_or_extra_pip_args():
    with pytest.raises(SystemExit) as caught:
        main_install(["--break-system-packages"], home=Path("/tmp/unused"), isatty=False)
    assert caught.value.code == 2
    with pytest.raises(SystemExit):
        main_install(["--pip-arg", "--no-deps"], home=Path("/tmp/unused"), isatty=False)


def test_refuses_port_5450_and_writes_nothing(tmp_path, capsys):
    runner = Runner()
    code = main_install(
        [
            "--yes",
            "--wheel",
            str(tmp_path / "demo.whl"),
            "--database-host",
            "127.0.0.1",
            "--database-port",
            "5450",
            "--database-name",
            "hermes_memory",
            "--database-user",
            "hermes",
        ],
        home=tmp_path / "home",
        runner=runner,
        isatty=False,
    )
    assert code == 2
    assert runner.calls == []
    assert not (tmp_path / "home" / "hermes-memory").exists()
    captured = capsys.readouterr()
    assert "5450" in captured.err
    assert PASSWORD_TOKEN not in captured.err


def test_refuses_port_5452_in_an_explicit_uri(tmp_path, capsys):
    runner = Runner()
    code = main_install(
        [
            "--yes",
            "--wheel",
            str(tmp_path / "demo.whl"),
            "--dsn",
            f"postgresql://hermes:{PASSWORD_TOKEN}@127.0.0.1:5452/hermes_memory_installed",
        ],
        home=tmp_path / "home",
        runner=runner,
        isatty=False,
    )
    captured = capsys.readouterr()
    assert code == 2
    assert runner.calls == []
    assert "5452" in captured.err
    assert PASSWORD_TOKEN not in captured.err
    assert PASSWORD_TOKEN not in captured.out
    assert "postgresql://" not in captured.err


def test_environment_dsn_is_not_a_choice(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "HYBRID_AGE_DSN",
        f"postgres://hermes:{PASSWORD_TOKEN}@127.0.0.1:5450/hermes_memory",
    )
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    runner = Runner()
    code = main_install(["--yes", "--wheel", str(wheel)], home=tmp_path / "home", runner=runner, isatty=False)
    assert code == 0
    state = _state(tmp_path / "home")
    assert state["database"] is None
    blob = json.dumps(state)
    assert "5450" not in blob
    assert PASSWORD_TOKEN not in blob


def test_partial_database_flags_are_refused(tmp_path):
    runner = Runner()
    code = main_install(
        ["--yes", "--wheel", str(tmp_path / "demo.whl"), "--database-host", "127.0.0.1"],
        home=tmp_path / "home",
        runner=runner,
        isatty=False,
    )
    assert code == 2
    assert runner.calls == []
    with pytest.raises(InstallError):
        parse_database(dsn=None, host="127.0.0.1", port=None, name=None, user=None)


def test_explicit_database_is_recorded_without_a_password_or_a_connection(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(
        "hermes_memory.librarian_install.open_database",
        lambda target: (_ for _ in ()).throw(AssertionError("connected")),
    )
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    runner = Runner()
    dsn = f"postgresql://hermes:{PASSWORD_TOKEN}@[::1]:5433/hm_throwaway"
    code = main_install(
        ["--yes", "--wheel", str(wheel), "--dsn", dsn],
        home=tmp_path / "home",
        runner=runner,
        isatty=False,
    )
    captured = capsys.readouterr()
    assert code == 0
    state = _state(tmp_path / "home")
    assert state["database"] == {"host": "::1", "port": 5433, "name": "hm_throwaway", "user": "hermes"}
    blob = (tmp_path / "home" / "hermes-memory" / "install.json").read_text(encoding="utf-8")
    assert PASSWORD_TOKEN not in blob
    assert "postgresql://" not in blob
    assert PASSWORD_TOKEN not in captured.out + captured.err
    assert all("dropdb" not in call and "psql" not in call and "docker" not in call for call in runner.calls)


def test_yes_does_not_choose_a_database_or_turn_the_provider_on(tmp_path):
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    code = main_install(["--yes", "--wheel", str(wheel)], home=tmp_path / "home", runner=Runner(), isatty=False)
    assert code == 0
    state = _state(tmp_path / "home")
    assert state["database"] is None
    assert state["provider_activated"] is False
    config = (tmp_path / "home" / "config.yaml").read_text(encoding="utf-8")
    assert "provider" not in config or "hybrid-age" not in config


def test_noninteractive_without_yes_writes_nothing(tmp_path):
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    runner = Runner()
    code = main_install(["--wheel", str(wheel)], home=tmp_path / "home", runner=runner, isatty=False)
    assert code == 2
    assert runner.calls == []
    assert not (tmp_path / "home").exists() or not any((tmp_path / "home").rglob("install.json"))


def test_external_dirs_wires_the_skill_parent_and_keeps_other_entries(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(
        "model: kept\nskills:\n  external_dirs: /already/skills\n",
        encoding="utf-8",
    )
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    code = main_install(
        ["--yes", "--no-skill", "--external-dirs", "--no-provider", "--wheel", str(wheel)],
        home=home,
        runner=Runner(),
        isatty=False,
    )
    assert code == 0
    import yaml

    config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    entry = str(home / "hermes-memory" / "skills")
    assert config["skills"]["external_dirs"] == ["/already/skills", entry]
    assert config["model"] == "kept"
    skill = home / "hermes-memory" / "skills" / "librarian-setup" / "SKILL.md"
    source = Path(__file__).resolve().parents[1] / SKILL_REL
    assert skill.read_bytes() == source.read_bytes()
    assert not (home / "skills" / "librarian-setup").exists()
    mode = (home / "hermes-memory" / "install.json").stat().st_mode
    assert stat.S_IMODE(mode) == 0o600
    assert stat.S_IMODE((home / "hermes-memory").stat().st_mode) == 0o700


def test_second_install_does_not_duplicate_external_dirs(tmp_path):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    args = ["--yes", "--wheel", str(wheel)]
    assert main_install(args, home=home, runner=Runner(), isatty=False) == 0
    assert main_install(args, home=home, runner=Runner(), isatty=False) == 0
    import yaml

    dirs = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))["skills"]["external_dirs"]
    assert dirs == [str(home / "hermes-memory" / "skills")]


def test_local_skill_copy_matches_the_build(tmp_path):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    code = main_install(
        ["--yes", "--skill", "--no-external-dirs", "--no-provider", "--wheel", str(wheel)],
        home=home,
        runner=Runner(),
        isatty=False,
    )
    assert code == 0
    source = Path(__file__).resolve().parents[1] / SKILL_REL
    copied = home / "skills" / "librarian-setup" / "SKILL.md"
    assert copied.read_bytes() == source.read_bytes()
    assert _state(home)["external_dirs_entry"] is None
    assert not (home / "config.yaml").exists()


def test_provider_flag_sets_hybrid_age_without_a_dsn(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("memory:\n  provider: built-in\n  other: stay\n", encoding="utf-8")
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    code = main_install(
        ["--yes", "--provider", "--no-skill", "--no-external-dirs", "--wheel", str(wheel)],
        home=home,
        runner=Runner(),
        isatty=False,
    )
    assert code == 0
    import yaml

    config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    assert config["memory"]["provider"] == "hybrid-age"
    assert config["memory"]["other"] == "stay"
    assert "hybrid_age" not in config
    text = (home / "config.yaml").read_text(encoding="utf-8")
    assert "HYBRID_AGE_DSN" not in text
    assert _state(home)["previous_provider"] == "built-in"


def test_manifest_names_are_recorded_and_not_migrated(tmp_path):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")

    class Fixture:
        def modules(self):
            return (ManifestModule("fixture_mod", enabled=False),)

    runner = Runner()
    code = main_install(
        ["--yes", "--no-skill", "--no-external-dirs", "--no-provider", "--wheel", str(wheel)],
        home=home,
        runner=runner,
        manifest=Fixture(),
        isatty=False,
    )
    assert code == 0
    assert _state(home)["manifest_modules"] == ["fixture_mod"]
    assert load_manifest().modules() == ()
    assert isinstance(load_manifest(), Sprint0Manifest)
    flat = [" ".join(call) for call in runner.calls]
    assert any(call.endswith("venv " + str(home / "hermes-memory" / "venv")) or call.endswith(
        "-m venv " + str(home / "hermes-memory" / "venv")
    ) or " -m venv " in call for call in flat)
    assert all("migrate" not in call for call in flat)
    pip = next(call for call in runner.calls if "pip" in call)
    assert pip == pip_install_command(home / "hermes-memory" / "venv" / "bin" / "python", wheel)
    assert "--no-deps" not in pip


def test_pip_failure_leaves_an_incomplete_record_and_hides_userinfo(tmp_path, capsys):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    runner = Runner(
        pip_code=1,
        pip_stderr=f"ERROR postgres://hermes:{PASSWORD_TOKEN}@127.0.0.1:5433/hm_throwaway\n",
    )
    code = main_install(["--yes", "--wheel", str(wheel)], home=home, runner=runner, isatty=False)
    captured = capsys.readouterr()
    assert code == 1
    assert _state(home)["status"] == "installing"
    assert PASSWORD_TOKEN not in captured.out + captured.err
    assert "postgres://" not in captured.out + captured.err


def test_missing_wheel_is_refused(tmp_path):
    code = main_install(["--yes"], home=tmp_path / "home", runner=Runner(), isatty=False)
    assert code == 2
    assert not (tmp_path / "home" / "hermes-memory").exists()


def test_both_skill_flags_are_refused(tmp_path):
    code = main_install(
        ["--yes", "--skill", "--no-skill", "--wheel", str(tmp_path / "demo.whl")],
        home=tmp_path / "home",
        runner=Runner(),
        isatty=False,
    )
    assert code == 2


def test_open_database_refuses_forbidden_ports_before_the_sprint0_stop():
    with pytest.raises(InstallError, match="refusing port 5450"):
        open_database(DatabaseTarget("127.0.0.1", 5450, "hm_throwaway", "hermes"))
    with pytest.raises(InstallError, match="refusing port 5452"):
        require_explicit_database(DatabaseTarget("127.0.0.1", 5452, "hm_throwaway", "hermes"))
    with pytest.raises(InstallError, match="does not open a database connection"):
        open_database(DatabaseTarget("127.0.0.1", 5433, "hm_throwaway", "hermes"))


def test_interactive_no_on_database_skips_the_fields(tmp_path, capsys):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    answers = iter(["yes", "no", "no", "no"])

    def answer(prompt: str) -> str:
        return next(answers)

    code = main_install(
        ["--wheel", str(wheel)],
        home=home,
        runner=Runner(),
        isatty=True,
        input_fn=answer,
    )
    assert code == 0
    assert _state(home)["database"] is None
    assert _state(home)["local_skill_dir"] is not None
    text = capsys.readouterr().out
    assert "Cost of yes:" in text
    assert "Cost of no:" in text


def test_uninstall_removes_owned_files_and_restores_config(tmp_path, capsys):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(
        "memory:\n  provider: built-in\nskills:\n  external_dirs:\n    - /already/skills\n",
        encoding="utf-8",
    )
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    assert main_install(
        ["--yes", "--skill", "--external-dirs", "--provider", "--wheel", str(wheel)],
        home=home,
        runner=Runner(),
        isatty=False,
    ) == 0
    capsys.readouterr()
    venv = home / "hermes-memory" / "venv"
    marker = venv / "owned.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("owned", encoding="utf-8")
    uninstall_runner = Runner()
    code = main_uninstall(["--force"], home=home, runner=uninstall_runner, isatty=False)
    captured = capsys.readouterr()
    assert code == 0
    assert uninstall_runner.calls == []
    assert not venv.exists()
    assert not (home / "skills" / "librarian-setup").exists()
    assert not (home / "hermes-memory" / "skills").exists()
    assert not (home / "hermes-memory" / "install.json").exists()
    import yaml

    config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    assert config["skills"]["external_dirs"] == ["/already/skills"]
    assert config["memory"]["provider"] == "built-in"
    assert "drop" in captured.out.lower()
    for word in ("dropdb", "psql", "docker", "apt"):
        assert word not in captured.out
        assert word not in captured.err


def test_uninstall_refuses_a_recorded_forbidden_port_without_connecting(tmp_path, capsys):
    home = tmp_path / "home"
    root = home / "hermes-memory"
    root.mkdir(parents=True)
    (root / "venv").mkdir()
    (root / "venv" / "keep-until-uninstall").write_text("x", encoding="utf-8")
    record = {
        "schema_version": 1,
        "product": "hermes-librarian",
        "venv": str(root / "venv"),
        "skill_source_copied": None,
        "local_skill_dir": None,
        "external_dirs_entry": None,
        "provider_activated": False,
        "previous_provider": None,
        "database": {"host": "127.0.0.1", "port": 5452, "name": "hermes_memory_installed", "user": "hermes"},
        "manifest_modules": [],
        "wheel": str(tmp_path / "demo.whl"),
        "status": "complete",
    }
    (root / "install.json").write_text(json.dumps(record), encoding="utf-8")
    called = []
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        "hermes_memory.librarian_install.open_database",
        lambda target: called.append(target),
    )
    code = main_uninstall(
        ["--force"],
        home=home,
        runner=lambda *args, **kwargs: called.append(args),
        isatty=False,
    )
    monkeypatch.undo()
    captured = capsys.readouterr()
    assert code == 0
    assert called == []
    assert not (root / "venv").exists()
    assert "5452" in captured.out
    assert "no connection" in captured.out.lower()


def test_uninstall_rejects_a_path_outside_the_install_root(tmp_path):
    home = tmp_path / "home"
    root = home / "hermes-memory"
    root.mkdir(parents=True)
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "secret-file").write_text("keep", encoding="utf-8")
    record = {
        "schema_version": 1,
        "product": "hermes-librarian",
        "venv": str(decoy),
        "skill_source_copied": None,
        "local_skill_dir": None,
        "external_dirs_entry": None,
        "provider_activated": False,
        "previous_provider": None,
        "database": None,
        "manifest_modules": [],
        "wheel": "wheel.whl",
        "status": "complete",
    }
    (root / "install.json").write_text(json.dumps(record), encoding="utf-8")
    code = main_uninstall(["--force"], home=home, isatty=False)
    assert code == 2
    assert (decoy / "secret-file").read_text(encoding="utf-8") == "keep"
    assert (root / "install.json").is_file()


def test_uninstall_rejects_a_symlinked_venv(tmp_path):
    home = tmp_path / "home"
    root = home / "hermes-memory"
    root.mkdir(parents=True)
    real = tmp_path / "real-venv"
    real.mkdir()
    (real / "marker").write_text("keep", encoding="utf-8")
    os.symlink(real, root / "venv")
    record = {
        "schema_version": 1,
        "product": "hermes-librarian",
        "venv": str(root / "venv"),
        "skill_source_copied": None,
        "local_skill_dir": None,
        "external_dirs_entry": None,
        "provider_activated": False,
        "previous_provider": None,
        "database": None,
        "manifest_modules": [],
        "wheel": "wheel.whl",
        "status": "complete",
    }
    (root / "install.json").write_text(json.dumps(record), encoding="utf-8")
    code = main_uninstall(["--force"], home=home, isatty=False)
    assert code == 2
    assert (real / "marker").is_file()
    assert (root / "install.json").is_file()


def test_uninstall_without_a_terminal_requires_force(tmp_path):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    assert main_install(["--yes", "--wheel", str(wheel)], home=home, runner=Runner(), isatty=False) == 0
    code = main_uninstall([], home=home, isatty=False)
    assert code == 2
    assert (home / "hermes-memory" / "install.json").is_file()


def test_uninstall_cancel_keeps_files(tmp_path):
    home = tmp_path / "home"
    wheel = tmp_path / "demo.whl"
    wheel.write_bytes(b"wheel")
    assert main_install(["--yes", "--wheel", str(wheel)], home=home, runner=Runner(), isatty=False) == 0
    code = main_uninstall([], home=home, isatty=True, input_fn=lambda prompt: "n")
    assert code == 0
    assert (home / "hermes-memory" / "install.json").is_file()


def test_malformed_state_deletes_nothing(tmp_path):
    home = tmp_path / "home"
    root = home / "hermes-memory"
    root.mkdir(parents=True)
    (root / "venv").mkdir()
    (root / "install.json").write_text("{", encoding="utf-8")
    code = main_uninstall(["--force"], home=home, isatty=False)
    assert code == 2
    assert (root / "venv").is_dir()


def test_real_venv_installs_the_wheels_declared_dependency(tmp_path, monkeypatch):
    wheels = tmp_path / "wheels"
    wheel = _tiny_wheels(wheels)
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(wheels))
    monkeypatch.delenv("PIP_INDEX_URL", raising=False)
    home = tmp_path / "home"
    code = main_install(
        ["--yes", "--no-skill", "--no-external-dirs", "--no-provider", "--wheel", str(wheel)],
        home=home,
        isatty=False,
    )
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
    outside = subprocess.run(
        [sys.executable, "-c", "import tiny_dep"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert outside.returncode != 0
