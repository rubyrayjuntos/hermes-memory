"""Row count for an enabled manifest module, on a throwaway *_eval database.

ROADMAP item V exit: the module that is on shows a row count. Turning its flag
off drops the panel and leaves conversation rows as they were. The count is a
read; this test writes only to its own ``modules_view_eval`` database.
Never connects to port 5450 or 5452. Skips when Postgres is not reachable.
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import psycopg
import pytest

from hermes_memory.module_doctor import (
    conversation_count,
    install_module,
    open_eval_database,
    prepare_eval_database,
    set_module_enabled,
)
from hermes_memory.module_manifest import load_manifest
from hermes_memory.module_view import acount_module_rows, enabled_module_panels, modules_snapshot

REPO = Path(__file__).resolve().parents[1]
EVAL_NAME = "modules_view_eval"


def _with_database(dsn: str, name: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, "", ""))


def _counter_for(dsn: str):
    def count(module):
        async def run():
            conn = await asyncpg.connect(dsn, timeout=5)
            try:
                return await acount_module_rows(conn, module)
            finally:
                await conn.close()

        return asyncio.run(run())

    return count


@pytest.mark.integration
def test_enabled_module_row_count_and_flag_off_keeps_conversations(hermes_test_dsn: str, tmp_path: Path):
    if urlsplit(hermes_test_dsn).port in (5450, 5452):
        pytest.skip("refusing to connect: port is out of scope")
    eval_dsn = _with_database(hermes_test_dsn, EVAL_NAME)
    try:
        prepare_eval_database(hermes_test_dsn, EVAL_NAME)
    except psycopg.OperationalError:
        pytest.skip("postgres not available")

    module_dir = tmp_path / "modules" / "reference"
    module_dir.mkdir(parents=True)
    shutil.copy(REPO / "modules" / "reference" / "manifest.yaml", module_dir / "manifest.yaml")
    shutil.copytree(REPO / "modules" / "reference" / "migrations", module_dir / "migrations")
    manifest_path = module_dir / "manifest.yaml"

    conn = open_eval_database(eval_dsn)
    try:
        conn.execute(
            "CREATE TABLE conversations (id BIGSERIAL PRIMARY KEY, session_id TEXT NOT NULL, "
            "agent_identity TEXT NOT NULL DEFAULT 'default', role TEXT NOT NULL, content TEXT)"
        )
        conn.execute(
            "INSERT INTO conversations (session_id, role, content) "
            "VALUES ('s', 'user', 'a'), ('s', 'assistant', 'b')"
        )
        conn.commit()

        # Off: no panel, and the module table is not queried.
        off = modules_snapshot(root=tmp_path, row_counter=_counter_for(eval_dsn))
        assert enabled_module_panels(off) == []

        set_module_enabled(manifest_path, True)
        install_module(manifest_path, conn, repo_root=tmp_path)
        conn.execute("INSERT INTO reference_note (source_turn_id, body) SELECT id, '' FROM conversations")
        conn.commit()
        before = conversation_count(conn)

        on = modules_snapshot(root=tmp_path, row_counter=_counter_for(eval_dsn))
        panels = enabled_module_panels(on)
        assert [p["name"] for p in panels] == ["reference"]
        assert panels[0]["row_count"] == 2
        module = load_manifest(tmp_path).get("reference")
        assert panels[0]["resources"]["ram"] == module.resources.ram == "not measured yet"

        set_module_enabled(manifest_path, False)
        after_off = modules_snapshot(root=tmp_path, row_counter=_counter_for(eval_dsn))
        assert enabled_module_panels(after_off) == []
        assert conversation_count(conn) == before == 2

        # Drift: on, but the table was dropped by hand.
        set_module_enabled(manifest_path, True)
        conn.execute("DROP TABLE reference_note")
        conn.commit()
        drift = modules_snapshot(root=tmp_path, row_counter=_counter_for(eval_dsn))
        panel = enabled_module_panels(drift)[0]
        assert panel["row_count"] is None
        assert panel["row_count_note"] == "drift: table reference_note is missing"
        assert conversation_count(conn) == 2
    finally:
        conn.close()
        prepare_eval_database(hermes_test_dsn, EVAL_NAME, drop_only=True)
