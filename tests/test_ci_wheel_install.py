"""Clean-venv wheel smoke keeps a disposable home and a non-connecting DSN."""

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci_wheel_install.py"


def load():
    spec = importlib.util.spec_from_file_location("ci_wheel_install", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def wheel():
    return load()


def test_install_env_hides_the_repo_and_any_inherited_dsn(wheel, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "src"))
    monkeypatch.setenv("HYBRID_AGE_DSN", "postgres://hermes:secret@127.0.0.1:9/other")
    env = wheel.install_env(tmp_path)
    assert "PYTHONPATH" not in env
    assert env["HYBRID_AGE_DSN"] == wheel.SMOKE_DSN
    assert env["HYBRID_AGE_DSN"].endswith("/hermes_ci_wheel")
    assert ":1/" in env["HYBRID_AGE_DSN"]
    assert env["HOME"] == str(tmp_path / "home")
    assert env["HERMES_HOME"] == str(tmp_path / "home" / ".hermes")
    assert "secret" not in env["HYBRID_AGE_DSN"]


def test_build_info_refuses_unknown_and_dirty_ci_wheels(wheel):
    wheel.assess_build_info({"sha": "a" * 40, "dirty": True}, ci=False)
    wheel.assess_build_info({"sha": "a" * 40, "dirty": False}, ci=True)
    with pytest.raises(ValueError):
        wheel.assess_build_info({"sha": "unknown", "dirty": False}, ci=False)
    with pytest.raises(ValueError):
        wheel.assess_build_info({"sha": "a" * 40, "dirty": True}, ci=True)


def test_workflows_name_the_free_checks_and_skip_operator_targets():
    root = Path(__file__).resolve().parents[1]
    ci = (root / ".github/workflows/ci.yml").read_text()
    health = (root / ".github/workflows/librarian-health.yml").read_text()
    schema = (root / "scripts/ci_schema_rehearsal.py").read_text()
    wheel_script = (root / "scripts/ci_wheel_install.py").read_text()
    for text in (ci, health, schema, wheel_script):
        assert "5450" not in text
        assert "5452" not in text
    assert "name: wheel (clean venv)" in ci
    assert "name: schema (fresh AGE)" in ci
    assert "name: release gate (static)" in ci
    assert "python scripts/ci_wheel_install.py" in ci
    assert "python scripts/ci_schema_rehearsal.py from-zero" in ci
    assert "--previous-tag v1.0.1" in ci
    assert "python scripts/release_gate.py\n" in ci
    assert "release_gate.py --live" not in ci
    assert "files: dist/*.whl" in ci
    assert "hermes-memory-wheel" in ci
    assert "github.event_name != 'schedule'" in ci
    assert "docker/Dockerfile" in health
    assert "pgvector/pgvector" not in health
    assert "hermes_ci_health" in health
    assert "hermes_pg_health" in health
