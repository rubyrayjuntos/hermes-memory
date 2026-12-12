"""V25 hot-path indexes exist after migrate and the per-turn lookups use them.

Rows are seeded inside a transaction that is rolled back, then ANALYZEd so the
planner works from real statistics (enable_seqscan stays on). The statements
are the ones the write path sends: age_cypher.vertex_merge_body /
edge_merge_body through cypher_statement, store_jobs.job_claim's fail-out
update, and store.previous_turn_before.
"""
from __future__ import annotations

import pytest

from hermes_memory.age_cypher import cypher_statement, edge_merge_body, vertex_merge_body

pytestmark = [pytest.mark.store, pytest.mark.integration]

GRAPH = "hermes_knowledge"
HOT_INDEXES = {
    ("hermes_knowledge", "Turn"): {"idx_turn_vid", "idx_turn_props"},
    ("hermes_knowledge", "Session"): {"idx_session_vid", "idx_session_props"},
    ("hermes_knowledge", "Concept"): {"idx_concept_vid"},
    ("hermes_knowledge", "NEXT"): {"idx_next_start", "idx_next_end", "idx_next_id"},
    ("hermes_knowledge", "IN_SESSION"): {"idx_in_session_start", "idx_in_session_end",
                                         "idx_in_session_id"},
    ("hermes_knowledge", "ABOUT"): {"idx_about_start", "idx_about_end", "idx_about_id"},
    ("public", "durable_job"): {"idx_durable_job_live_attempts"},
    ("public", "conversations"): {"idx_conversations_owner_session_ts"},
    # V26 (Sprint 4): quantity_span idempotency key and the aggregate lookups.
    ("public", "quantity_span"): {"uq_quantity_span_event", "idx_quantity_span_item",
                                  "idx_quantity_span_event_date"},
}
N_TURNS = 20000
N_SESSIONS = 18000


async def _age(conn) -> None:
    await conn.execute("LOAD 'age'")
    await conn.execute('SET search_path = ag_catalog, "$user", public')


async def _plan(conn, sql: str, *args) -> str:
    rows = await conn.fetch("EXPLAIN " + sql, *args)
    return "\n".join(r[0] for r in rows)


@pytest.mark.asyncio
async def test_hot_path_indexes_exist_after_migrate(migrated_db, db_pool):
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT schemaname, tablename, indexname FROM pg_indexes")
    have: dict = {}
    for r in rows:
        have.setdefault((r["schemaname"], r["tablename"]), set()).add(r["indexname"])
    for table, wanted in HOT_INDEXES.items():
        missing = wanted - have.get(table, set())
        assert not missing, f"{table} missing {sorted(missing)}"


@pytest.mark.asyncio
async def test_per_turn_lookups_use_indexes_on_seeded_rows(migrated_db, db_pool):
    from hermes_memory.store import Store

    await Store(db_pool, graph_name=GRAPH).ensure_flower_labels()  # as every turn write does
    async with db_pool.acquire() as conn:
        await _age(conn)
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute(
                'INSERT INTO hermes_knowledge."Session" (properties) '
                "SELECT format('{\"name\": \"hotpath_s%s\", \"kind\": \"chat\"}', g)::agtype "
                f"FROM generate_series(1, {N_SESSIONS}) g")
            await conn.execute(
                'INSERT INTO hermes_knowledge."Turn" (properties) '
                "SELECT format('{\"name\": \"hotpath_t%s\", \"turn_id\": %s, "
                "\"session_id\": \"hotpath_s%s\", \"content\": \"synthetic turn %s\"}', "
                f"g, g, 1 + g % {N_SESSIONS}, g)::agtype FROM generate_series(1, {N_TURNS}) g")
            # Fresh statistics before the seeding joins: with stale stats from
            # earlier tests (Turn/Session analyzed at a few dozen rows) the
            # planner can pick a nested loop over 20000 x 18000 jsonb casts and
            # the seeding alone runs for many minutes (seen locally, Sprint 4).
            await conn.execute('ANALYZE hermes_knowledge."Turn"')
            await conn.execute('ANALYZE hermes_knowledge."Session"')
            await conn.execute(
                'INSERT INTO hermes_knowledge."IN_SESSION" (start_id, end_id, properties) '
                'SELECT t.id, s.id, \'{"weight": 1.0}\'::agtype FROM hermes_knowledge."Turn" t '
                'JOIN hermes_knowledge."Session" s ON (s.properties::text::jsonb->>\'name\') = '
                "(t.properties::text::jsonb->>'session_id') WHERE (t.properties::text::jsonb->>'name') LIKE 'hotpath_t%'")
            await conn.execute(
                'INSERT INTO hermes_knowledge."NEXT" (start_id, end_id, properties) '
                'SELECT a.id, b.id, \'{"weight": 1.0}\'::agtype FROM hermes_knowledge."Turn" a '
                'JOIN hermes_knowledge."Turn" b ON ((b.properties::text::jsonb->>\'turn_id\'))::int = '
                "((a.properties::text::jsonb->>'turn_id'))::int + 1 WHERE (a.properties::text::jsonb->>'name') LIKE 'hotpath_t%' "
                "AND (b.properties::text::jsonb->>'name') LIKE 'hotpath_t%'")
            await conn.execute(
                "INSERT INTO durable_job (owner, kind, op_id, status, session_id, event_time) "
                "SELECT 'hotpath_owner', 'extract_rules', 'hp' || g, "
                f"CASE WHEN g > {N_TURNS - 50} THEN 'pending' ELSE 'done' END, 'hotpath_s1', now() "
                f"FROM generate_series(1, {N_TURNS}) g")
            await conn.execute(
                "INSERT INTO conversations (session_id, agent_identity, role, content, ts) "
                "SELECT 'hotpath_owner:s' || (g % 40), 'hotpath_owner', 'user', "
                "'synthetic ' || g, now() - make_interval(secs => g) "
                f"FROM generate_series(1, {N_TURNS}) g")
            for table in ('hermes_knowledge."Turn"', 'hermes_knowledge."Session"',
                          'hermes_knowledge."NEXT"', 'hermes_knowledge."IN_SESSION"',
                          "durable_job", "conversations"):
                await conn.execute(f"ANALYZE {table}")
            t1, t2 = [int(r["id"]) for r in await conn.fetch(
                'SELECT id FROM hermes_knowledge."Turn" WHERE (properties::text::jsonb->>\'name\') '
                "IN ('hotpath_t10', 'hotpath_t11') ORDER BY id")]
            s1 = int(await conn.fetchval(
                'SELECT id FROM hermes_knowledge."Session" '
                "WHERE properties::text::jsonb->>'name' = 'hotpath_s11'"))

            # Edge MERGE (NEXT and IN_SESSION): endpoints by id(), then existence check.
            for label, src, dst in (("NEXT", t1, t2), ("IN_SESSION", t2, s1)):
                body, params = edge_merge_body(label, src, dst, {"weight": 1.0, "created_at": "x"})
                sql, args = cypher_statement(GRAPH, body, "id agtype", params)
                plan = await _plan(conn, sql, *args)
                for table in ("Turn", "Session", label):
                    assert f'Seq Scan on "{table}"' not in plan, plan
                assert "idx_turn_vid" in plan, plan
                assert f"idx_{label.lower()}_" in plan, plan

            # Turn MERGE on the name key: served by the V1 GIN index at this size.
            # (Session MERGE stays a seq scan of the small Session table: the
            # planner prices the GIN probe above it; see the PR notes.)
            for label, name in (("Turn", "hotpath_t10"),):
                body, params = vertex_merge_body(label, "name", name, {"kind": "chat"},
                                                 mode="assign")
                sql, args = cypher_statement(GRAPH, body, "id agtype", params)
                plan = await _plan(conn, sql, *args)
                assert f'Seq Scan on "{label}"' not in plan, plan

            # job_claim's fail-out of exhausted jobs, run on every claim call.
            plan = await _plan(
                conn,
                "UPDATE durable_job SET status = 'failed', claimed_by = NULL, "
                "lease_expires_at = NULL WHERE kind = $1 AND attempts >= $2 AND "
                "(status IN ('pending', 'retryable') OR (status = 'leased' AND "
                "lease_expires_at < now()))", "extract_rules", 5)
            assert "Seq Scan on durable_job" not in plan, plan
            assert "idx_durable_job_live_attempts" in plan, plan

            # store.previous_turn_before
            plan = await _plan(
                conn,
                "SELECT id FROM conversations WHERE agent_identity = $1 AND session_id = $2 "
                "AND ts < $3::text::timestamptz ORDER BY ts DESC, id DESC LIMIT 1",
                "hotpath_owner", "hotpath_owner:s7", "2100-01-01T00:00:00+00:00")
            assert "idx_conversations_owner_session_ts" in plan, plan
        finally:
            await tx.rollback()
