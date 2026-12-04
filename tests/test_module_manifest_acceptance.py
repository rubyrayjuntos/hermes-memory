"""Throwaway *_eval acceptance for the reference module.

Install from the manifest, enable the fixture, migrate, turn the flag off,
and show the doctor reports drift after that module's table is dropped by
hand. The conversation row count stays the same across that rollback.

This test never connects to port 5450 or 5452. It skips when Postgres is
not reachable. It does not print a DSN.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from hermes_memory.module_doctor import (
    conversation_count,
    doctor_connection,
    install_module,
    module_history_version,
    open_eval_database,
    prepare_eval_database,
    set_module_enabled,
)
from hermes_memory.module_manifest import ManifestError, load_manifest, load_manifest_text

REPO = Path(__file__).resolve().parents[1]
EVAL_NAME = "manifest_module_eval"
INSERTED_CONVERSATIONS = 3


def _with_database(dsn: str, name: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, "", ""))


def _refuse_forbidden_port(dsn: str) -> None:
    port = urlsplit(dsn).port
    if port in (5450, 5452):
        pytest.skip(f"refusing to connect: port {port} is out of scope")


@pytest.mark.integration
def test_install_enable_migrate_rollback_and_drift(hermes_test_dsn: str, tmp_path: Path):
    _refuse_forbidden_port(hermes_test_dsn)
    eval_dsn = _with_database(hermes_test_dsn, EVAL_NAME)
    assert urlsplit(eval_dsn).path.rsplit("/", 1)[-1] == EVAL_NAME
    assert EVAL_NAME.endswith("_eval")

    try:
        prepare_eval_database(hermes_test_dsn, EVAL_NAME)
    except psycopg.OperationalError:
        pytest.skip("postgres not available")

    module_dir = tmp_path / "modules" / "reference"
    module_dir.mkdir(parents=True)
    shutil.copy(REPO / "modules" / "reference" / "manifest.yaml", module_dir / "manifest.yaml")
    manifest_path = module_dir / "manifest.yaml"

    conn = open_eval_database(eval_dsn)
    try:
        conn.execute(
            """
            CREATE TABLE conversations (
                id BIGSERIAL PRIMARY KEY,
                session_id TEXT NOT NULL,
                agent_identity TEXT NOT NULL DEFAULT 'default',
                role TEXT NOT NULL,
                content TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO conversations (session_id, agent_identity, role, content)
            VALUES
                ('session-1', 'owner-a', 'user', 'one'),
                ('session-1', 'owner-a', 'assistant', 'two'),
                ('session-1', 'owner-a', 'user', 'three')
            """
        )
        before = conversation_count(conn)
        assert before == INSERTED_CONVERSATIONS

        off = load_manifest_text(manifest_path.read_text(encoding="utf-8"), source=str(manifest_path))
        assert off.enabled is False
        quiet = doctor_connection(load_manifest(tmp_path), conn)
        assert "drift:" not in quiet
        with pytest.raises(ManifestError, match="enabled"):
            install_module(manifest_path, conn, repo_root=REPO)

        set_module_enabled(manifest_path, True)
        enabled = load_manifest(tmp_path).get("reference")
        assert enabled.enabled is True
        install_module(manifest_path, conn, repo_root=REPO)
        present = conn.execute("SELECT to_regclass('public.reference_note')").fetchone()
        assert present is not None and present[0] is not None
        recorded = conn.execute(
            "SELECT version FROM migration_history WHERE version = %s",
            (module_history_version(enabled),),
        ).fetchone()
        assert recorded is not None
        assert recorded[0] == "module:reference:V1"

        healthy = doctor_connection(load_manifest(tmp_path), conn)
        assert "RAM: not measured yet" in healthy
        assert "VRAM: not measured yet" in healthy
        assert "Data leaving the machine: none" in healthy
        assert "drift:" not in healthy

        set_module_enabled(manifest_path, False)
        rolled = load_manifest(tmp_path).get("reference")
        assert rolled.enabled is False
        after_rollback = conversation_count(conn)
        assert after_rollback == before, (
            f"conversation row count changed across rollback: {before} -> {after_rollback}"
        )

        conn.execute("DROP TABLE reference_note")
        report = doctor_connection(load_manifest(tmp_path), conn)
        assert "drift:" in report
        assert "reference" in report
        assert "reference_note" in report
        assert "RAM: not measured yet" in report
        assert "VRAM: not measured yet" in report
        assert "Data leaving the machine: none" in report
        after_drop = conversation_count(conn)
        assert after_drop == before, (
            f"conversation row count changed after dropping the module table: {before} -> {after_drop}"
        )
        print(
            f"conversation_row_count_before={before} "
            f"after_rollback={after_rollback} after_drop={after_drop}"
        )
        conn.commit()
    finally:
        conn.close()
        prepare_eval_database(hermes_test_dsn, EVAL_NAME, drop_only=True)


@pytest.mark.integration
def test_core_migrate_with_module_off_creates_no_reference_note(hermes_test_dsn: str):
    """Core migrate applies sql/migrations only. The reference module stays off."""
    import subprocess
    import sys
    from urllib.parse import urlsplit

    _refuse_forbidden_port(hermes_test_dsn)
    name = "manifest_core_off_eval"
    eval_dsn = _with_database(hermes_test_dsn, name)
    try:
        prepare_eval_database(hermes_test_dsn, name)
    except psycopg.OperationalError:
        pytest.skip("postgres not available")
    password = urlsplit(eval_dsn).password or ""
    try:
        result = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "migrate.py"), "--dsn", eval_dsn],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        detail = (result.stderr or "").replace(password, "***") if password else (result.stderr or "")
        code = result.returncode
        assert code == 0, f"core migrate failed: {detail[-400:]}"
        module = load_manifest(REPO).get("reference")
        assert module.enabled is False
        conn = open_eval_database(eval_dsn)
        try:
            present = conn.execute("SELECT to_regclass('public.reference_note')").fetchone()
            assert present is not None and present[0] is None
            versions = [row[0] for row in conn.execute("SELECT version FROM migration_history").fetchall()]
            assert "V1" in versions
            assert "V24" in versions
            assert "module:reference:V1" not in versions
            report = doctor_connection(load_manifest(REPO), conn)
            assert "drift:" not in report
            assert "RAM: not measured yet" in report
        finally:
            conn.close()
    finally:
        try:
            prepare_eval_database(hermes_test_dsn, name, drop_only=True)
        except Exception:
            pass


def test_doctor_cli_refuses_forbidden_ports_without_printing_a_secret(capsys):
    from hermes_memory.module_doctor import main

    code = main(["--dsn", "postgres://hermes:supersecret@127.0.0.1:5452/manifest_module_eval"])
    assert code == 2
    captured = capsys.readouterr()
    assert "5452" in captured.err
    assert "supersecret" not in captured.out
    assert "supersecret" not in captured.err

    code = main(["--dsn", "postgres://hermes:supersecret@127.0.0.1:5450/manifest_module_eval"])
    assert code == 2
    captured = capsys.readouterr()
    assert "5450" in captured.err
    assert "supersecret" not in captured.err


def test_doctor_cli_refuses_a_database_that_is_not_throwaway_eval(capsys):
    from hermes_memory.module_doctor import main

    code = main(["--dsn", "postgres://hermes@127.0.0.1:5432/hermes_memory"])
    assert code == 2
    captured = capsys.readouterr()
    assert "hermes_memory" in captured.err
    assert "supersecret" not in captured.err

    code = main(["--dsn", "postgres://hermes@127.0.0.1:5432/hermes_memory_installed"])
    assert code == 2
    assert "hermes_memory_installed" in capsys.readouterr().err


def test_install_does_not_touch_the_connection_when_the_flag_is_off(tmp_path: Path):
    path = tmp_path / "manifest.yaml"
    shipped = (REPO / "modules" / "reference" / "manifest.yaml").read_text(encoding="utf-8")
    path.write_text(shipped, encoding="utf-8")

    class Boom:
        def execute(self, *args, **kwargs):
            raise AssertionError("the database was touched while the module was off")

        def commit(self):
            raise AssertionError("commit while the module was off")

    with pytest.raises(ManifestError, match="enabled"):
        install_module(path, Boom(), repo_root=REPO)
