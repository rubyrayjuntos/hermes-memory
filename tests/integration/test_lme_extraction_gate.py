"""The extraction drain gate SQL runs against the migrated schema (hermes_test only)."""
from __future__ import annotations

import asyncio
import os
import uuid
from urllib.parse import urlparse

import pytest

pytestmark = [pytest.mark.store, pytest.mark.integration]


def _dsn() -> str:
    dsn = os.environ.get("PG_DSN_HERMES_TEST") or os.environ.get("HYBRID_AGE_DSN") or ""
    if not dsn:
        pytest.skip("no hermes_test DSN")
    parsed = urlparse(dsn)
    assert parsed.path.lstrip("/").split("?", 1)[0] == "hermes_test"
    assert parsed.port not in (5450, 5452)
    return dsn


def test_gate_counts_pending_extraction_jobs_for_one_owner_only():
    import asyncpg
    from scripts.lme_ingest_tools import extraction_backlog

    owner = f"lme-gate-{uuid.uuid4().hex[:8]}"
    other = owner + "-other"

    async def run():
        conn = await asyncpg.connect(_dsn())
        try:
            assert await extraction_backlog(conn, owner) == {
                "pending_jobs": 0, "parked_jobs": 0, "claims_missing_vec": 0}
            for who, kind in ((owner, "extract_rules"), (owner, "capture"),
                              (other, "extract_rules")):
                await conn.execute(
                    "INSERT INTO durable_job (owner, kind, op_id) VALUES ($1, $2, $3)",
                    who, kind, uuid.uuid4().hex)
            counts = await extraction_backlog(conn, owner)
            assert counts["pending_jobs"] == 1
            assert counts["claims_missing_vec"] == 0
        finally:
            await conn.execute("DELETE FROM durable_job WHERE owner IN ($1, $2)", owner, other)
            await conn.close()

    asyncio.run(run())
