"""Helpers and guards for the installer front door.

hermes-librarian-install is an alias of hermes-memory-install. The wheel
install itself is covered in tests/test_install_front_door.py.
"""

from __future__ import annotations

import base64
import hashlib
import zipfile
from pathlib import Path

import pytest

from hermes_memory.librarian_install import (
    INSTALL_OPTIONS,
    DatabaseTarget,
    InstallError,
    main_install,
    open_database,
    pip_install_command,
    render_option,
    require_explicit_database,
)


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
        main_install(["--break-system-packages"])
    assert caught.value.code == 2
    with pytest.raises(SystemExit):
        main_install(["--pip-arg", "--no-deps"])


def test_open_database_refuses_forbidden_ports_before_the_sprint0_stop():
    with pytest.raises(InstallError, match="refusing port 5450"):
        open_database(DatabaseTarget("127.0.0.1", 5450, "hm_throwaway", "hermes"))
    with pytest.raises(InstallError, match="refusing port 5452"):
        require_explicit_database(DatabaseTarget("127.0.0.1", 5452, "hm_throwaway", "hermes"))
    with pytest.raises(InstallError, match="does not open a database connection"):
        open_database(DatabaseTarget("127.0.0.1", 5433, "hm_throwaway", "hermes"))
