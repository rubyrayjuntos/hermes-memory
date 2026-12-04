"""Owner B's delete removes none of owner A's rows.

The two owners share one session id, which is the case that makes a
session-scoped graph delete unsafe. Each owner gets conversation turns
with embeddings, a work_event, AGE Turn vertices and NEXT / IN_SESSION
edges, and FK children (uptakes, claims, evidence, turn_entity, work_item
and its children, conversation passports).

Deletes under test:

- ``delete_owner_rows`` (LongMemEval ingest wipe)
- ``Store.delete_spans`` (span / session deletion entrypoint)
- ``Store.remove_memory_entries`` (what ``on_memory_write(action="remove")`` runs)

A's snapshot is taken before the delete and must match after it. The
database is the CI service database ``hermes_test``, never port 5450 or
5452 and never ``hermes_memory_installed``.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import pytest

from hermes_memory.embed import vec_to_literal
from hermes_memory.session_kind import classify_session_kind

pytestmark = [pytest.mark.store, pytest.mark.integration]

_REPO = Path(__file__).resolve().parents[2]
_INGEST = (
    _REPO
    / "docs"
    / "evals"
    / "longmemeval"
    / "500_run"
    / "scripts"
    / "lme_full_ingest.py"
)
SESSION = "owner-iso-session"
OWNER_A = "owner-iso-a"
OWNER_B = "owner-iso-b"
SHARED_NOTE = "owner-iso shared note"
GRAPH = "hermes_knowledge"


def _assert_ci_service_dsn(dsn: str) -> None:
    parsed = urlparse(dsn)
    database = parsed.path.lstrip("/").split("?", 1)[0]
    assert database == "hermes_test", database
    assert parsed.port not in (5450, 5452)
    assert ":5450" not in dsn and ":5452" not in dsn
    assert "hermes_memory_installed" not in dsn


def _vec(seed: int) -> str:
    values = [0.0] * 768
    values[0] = 0.11 + (seed / 1000.0)
    values[1 + (seed % 20)] = 0.37
    return vec_to_literal(values)


def _rows(records, columns: tuple[str, ...]) -> tuple:
    return tuple(tuple(record[column] for column in columns) for record in records)


def _delete_owner_rows_on_pool():
    scripts = str(_INGEST.parent)
    added = scripts not in sys.path
    if added:
        sys.path.insert(0, scripts)
    spec = importlib.util.spec_from_file_location("lme_full_ingest_owner_iso", _INGEST)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {_INGEST}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        if added and scripts in sys.path:
            sys.path.remove(scripts)
    fn = getattr(module, "delete_owner_rows_on_pool", None)
    assert fn is not None, (
        "delete_owner_rows_on_pool must be the awaitable body delete_owner_rows runs"
    )
    return fn


def _ag_int(raw) -> int:
    return int(str(raw).strip().strip('"'))


async def _cypher_count(pool, body: str) -> int:
    async with pool.acquire() as conn:
        await conn.execute("LOAD 'age';")
        await conn.execute("SET search_path = ag_catalog, public;")
        try:
            row = await conn.fetchrow(
                "SELECT * FROM cypher('hermes_knowledge', $$ " + body + " $$) AS (c agtype)"
            )
        finally:
            await conn.execute("SET search_path = public;")
    if row is None:
        return 0
    return _ag_int(row["c"])


async def _count_vertex(pool, vid: int) -> int:
    return await _cypher_count(pool, f"MATCH (n) WHERE id(n) = {int(vid)} RETURN count(n)")


async def _count_edge(pool, label: str, src: int, dst: int) -> int:
    if label not in {"NEXT", "IN_SESSION"}:
        raise ValueError(label)
    return await _cypher_count(
        pool,
        f"MATCH (a)-[r:{label}]->(b) "
        f"WHERE id(a) = {int(src)} AND id(b) = {int(dst)} RETURN count(r)",
    )


async def _purge_session_graph(store) -> None:
    """Drop only this test's session flower. Not a product delete.

    Each Cypher write has its own savepoint. A failed delete rolls back to
    that savepoint and raises, so a leftover vertex is visible.
    """
    from hermes_memory.age_cypher import savepoint_name

    await store.ensure_flower_labels()
    bodies = (
        "MATCH (t:Turn) WHERE t.session_id = 'owner-iso-session' DETACH DELETE t RETURN count(t)",
        "MATCH (s:Session) WHERE s.name = 'owner-iso-session' DETACH DELETE s RETURN count(s)",
    )
    async with store.pool.acquire() as conn:
        await conn.execute("LOAD 'age';")
        await conn.execute("SET search_path = ag_catalog, public;")
        try:
            async with conn.transaction():
                for idx, body in enumerate(bodies):
                    sp = savepoint_name("owner_iso_purge", idx)
                    await conn.execute(f"SAVEPOINT {sp}")
                    try:
                        await conn.fetch(
                            "SELECT * FROM cypher('hermes_knowledge', $$ "
                            + body
                            + " $$) AS (c agtype)"
                        )
                        await conn.execute(f"RELEASE SAVEPOINT {sp}")
                    except Exception:
                        await conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                        try:
                            await conn.execute(f"RELEASE SAVEPOINT {sp}")
                        except Exception:
                            pass
                        raise
        finally:
            await conn.execute("SET search_path = public;")


@dataclass(frozen=True)
class Planted:
    owner: str
    span_ids: tuple[int, int]
    turn_vids: tuple[int, int]
    in_session: tuple[tuple[int, int], tuple[int, int]]
    next_edge: tuple[int, int]


async def _plant(store, owner: str, *, city: str, vec_seed: int) -> Planted:
    user_content = (
        f"{owner} asks to keep the owner-isolation widget plan, including the "
        f"{city} note, and to leave the other owner's rows untouched."
    )
    assistant_content = (
        f"{owner} assistant confirms the owner-isolation widget plan for {city} "
        "stays stored, and the other owner's rows stay stored too."
    )
    user_id = await store.insert_turn(
        SESSION, owner, "user", user_content, _vec(vec_seed),
    )
    assistant_id = await store.insert_turn(
        SESSION, owner, "assistant", assistant_content, _vec(vec_seed + 10),
    )
    assert user_id is not None and assistant_id is not None
    user_id, assistant_id = int(user_id), int(assistant_id)

    await store.record_rule_claims(
        user_id, [{"subject": "Raul", "verb": "lives in", "object": city}],
    )
    await store.write_uptake(user_id, assistant_id, "accepted")

    async with store.pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO work_event
                (owner, session_id, span_id, source_event_id, tool, summary, content_hash)
            VALUES ($1, $2, $3, $4, 'pytest', $5, $6)
            """,
            owner,
            SESSION,
            assistant_id,
            f"{owner}-evt-1",
            f"{owner} tool digest",
            f"{vec_seed:064x}"[-64:],
        )
        item_id = await conn.fetchval(
            """
            INSERT INTO work_item
                (owner, session_id, topic_key, source_op_id, ask_summary, status,
                 ask_span_id, extractor_version, embedding)
            VALUES ($1, $2, $3, $4, $5, 'done', $6, 'owner-iso-test', $7::vector)
            RETURNING id
            """,
            owner,
            SESSION,
            f"topic-{owner}",
            f"{owner}-op",
            f"{owner} asked to store the widget plan",
            user_id,
            _vec(vec_seed + 20),
        )
        await conn.execute(
            """
            INSERT INTO work_item_current (owner, topic_key, work_item_id)
            VALUES ($1, $2, $3)
            """,
            owner,
            f"topic-{owner}",
            item_id,
        )
        await conn.execute(
            """
            INSERT INTO work_artifact (owner, work_item_id, kind, ref)
            VALUES ($1, $2, 'file', $3)
            """,
            owner,
            item_id,
            f"{owner}.py",
        )
        await conn.execute(
            """
            INSERT INTO memory_entries
                (agent_identity, target, content, embedding, metadata, embed_model, embed_dim)
            VALUES ($1, 'memory', $2, $3::vector, '{}'::jsonb, 'nomic-embed-text', 768)
            """,
            owner,
            f"{SHARED_NOTE} kept for {owner} only",
            _vec(vec_seed + 30),
        )

    await store.ensure_flower_labels()
    now = datetime.now(timezone.utc).isoformat()
    turn_vids = await store.merge_vertices_batched([
        ("Turn", {
            "name": f"turn_{user_id}",
            "session_id": SESSION,
            "turn_id": user_id,
            "content": user_content[:200],
            "created_at": now,
        }),
        ("Turn", {
            "name": f"turn_{assistant_id}",
            "session_id": SESSION,
            "turn_id": assistant_id,
            "content": assistant_content[:200],
            "created_at": now,
        }),
    ])
    session_vids = await store.merge_vertices_batched([
        ("Session", {
            "name": SESSION,
            "kind": classify_session_kind(SESSION),
            "created_at": now,
        }),
    ])
    assert turn_vids[0] and turn_vids[1] and session_vids[0], (turn_vids, session_vids)
    user_vid, assistant_vid = int(turn_vids[0]), int(turn_vids[1])
    session_vid = int(session_vids[0])
    edges = [
        ("IN_SESSION", user_vid, session_vid),
        ("IN_SESSION", assistant_vid, session_vid),
        ("NEXT", user_vid, assistant_vid),
    ]
    props = {edge: {"weight": 1.0, "cosine": 1.0, "created_at": now} for edge in edges}
    assert await store.merge_edges_batched(edges, edge_props=props) == 3

    shared = await store.upsert_noun("OwnerIsoWidget", "tool")
    own = await store.upsert_noun(f"OwnerIso{owner}", "tool")
    await store.write_passports([
        {
            "chunk_id": f"conv_{user_id}",
            "source": "conversation",
            "noun_id": shared,
            "vertex_id": user_vid,
            "session_id": SESSION,
            "turn_id": user_id,
            "conf": 0.9,
            "graph_name": GRAPH,
        },
        {
            "chunk_id": f"conv_{user_id}",
            "source": "conversation",
            "noun_id": own,
            "vertex_id": user_vid,
            "session_id": SESSION,
            "turn_id": user_id,
            "conf": 0.8,
            "graph_name": GRAPH,
        },
    ])
    return Planted(
        owner=owner,
        span_ids=(user_id, assistant_id),
        turn_vids=(user_vid, assistant_vid),
        in_session=((user_vid, session_vid), (assistant_vid, session_vid)),
        next_edge=(user_vid, assistant_vid),
    )


async def _sql_snapshot(pool, owner: str, span_ids: tuple[int, int]) -> dict:
    async with pool.acquire() as conn:
        await conn.execute("SET search_path = public")
        conversations = await conn.fetch(
            """
            SELECT id, session_id, role, content, embedding::text AS embedding
              FROM conversations
             WHERE agent_identity = $1
             ORDER BY id
            """,
            owner,
        )
        events = await conn.fetch(
            """
            SELECT id, session_id, span_id, tool, summary, content_hash
              FROM work_event
             WHERE owner = $1
             ORDER BY id
            """,
            owner,
        )
        items = await conn.fetch(
            """
            SELECT id, session_id, topic_key, ask_span_id, status, embedding::text AS embedding
              FROM work_item
             WHERE owner = $1
             ORDER BY id
            """,
            owner,
        )
        current = await conn.fetch(
            """
            SELECT topic_key, work_item_id
              FROM work_item_current
             WHERE owner = $1
             ORDER BY topic_key
            """,
            owner,
        )
        artifacts = await conn.fetch(
            """
            SELECT id, work_item_id, kind, ref
              FROM work_artifact
             WHERE owner = $1
             ORDER BY id
            """,
            owner,
        )
        uptakes = await conn.fetch(
            """
            SELECT uptake_id, prior_span_id, next_span_id, value
              FROM uptakes
             WHERE prior_span_id = ANY($1::bigint[])
                OR next_span_id = ANY($1::bigint[])
             ORDER BY uptake_id
            """,
            list(span_ids),
        )
        evidence = await conn.fetch(
            """
            SELECT id, span_id, verb, object_surface, state
              FROM claim_evidence
             WHERE owner = $1
             ORDER BY id
            """,
            owner,
        )
        claims = await conn.fetch(
            """
            SELECT claim_id, span_id, verb, object, status
              FROM claims
             WHERE owner = $1
             ORDER BY claim_id
            """,
            owner,
        )
        turn_entity = await conn.fetch(
            """
            SELECT span_id, entity_id, surface
              FROM turn_entity
             WHERE owner = $1
             ORDER BY span_id, entity_id
            """,
            owner,
        )
        chunks = await conn.fetch(
            """
            SELECT chunk_id, source, noun_id, turn_id
              FROM memory_chunk_nodes
             WHERE turn_id = ANY($1::bigint[])
             ORDER BY chunk_id, noun_id
            """,
            list(span_ids),
        )
        entries = await conn.fetch(
            """
            SELECT id, target, content, embedding::text AS embedding
              FROM memory_entries
             WHERE agent_identity = $1
             ORDER BY id
            """,
            owner,
        )
    return {
        "conversations": _rows(
            conversations, ("id", "session_id", "role", "content", "embedding"),
        ),
        "work_event": _rows(
            events, ("id", "session_id", "span_id", "tool", "summary", "content_hash"),
        ),
        "work_item": _rows(
            items, ("id", "session_id", "topic_key", "ask_span_id", "status", "embedding"),
        ),
        "work_item_current": _rows(current, ("topic_key", "work_item_id")),
        "work_artifact": _rows(artifacts, ("id", "work_item_id", "kind", "ref")),
        "uptakes": _rows(uptakes, ("uptake_id", "prior_span_id", "next_span_id", "value")),
        "claim_evidence": _rows(evidence, ("id", "span_id", "verb", "object_surface", "state")),
        "claims": _rows(claims, ("claim_id", "span_id", "verb", "object", "status")),
        "turn_entity": _rows(turn_entity, ("span_id", "entity_id", "surface")),
        "memory_chunk_nodes": _rows(chunks, ("chunk_id", "source", "noun_id", "turn_id")),
        "memory_entries": _rows(entries, ("id", "target", "content", "embedding")),
    }


async def _graph_snapshot(pool, planted: Planted) -> dict:
    turns = []
    for vid in planted.turn_vids:
        turns.append(await _count_vertex(pool, vid))
    in_session = []
    for src, dst in planted.in_session:
        in_session.append(await _count_edge(pool, "IN_SESSION", src, dst))
    nxt = await _count_edge(pool, "NEXT", planted.next_edge[0], planted.next_edge[1])
    return {"turns": tuple(turns), "in_session": tuple(in_session), "next": nxt}


def _assert_planted(sql: dict, graph: dict) -> None:
    assert len(sql["conversations"]) == 2
    assert all(row[4] for row in sql["conversations"])
    assert len(sql["work_event"]) == 1
    assert sql["work_event"][0][2] is not None
    assert len(sql["work_item"]) == 1 and sql["work_item"][0][5]
    assert len(sql["work_item_current"]) == 1
    assert len(sql["work_artifact"]) == 1
    assert len(sql["uptakes"]) == 1
    assert len(sql["claim_evidence"]) >= 1
    assert len(sql["claims"]) >= 1
    assert len(sql["turn_entity"]) >= 1
    assert len(sql["memory_chunk_nodes"]) == 2
    assert len(sql["memory_entries"]) == 1 and sql["memory_entries"][0][3]
    assert graph["turns"] == (1, 1)
    assert graph["in_session"] == (1, 1)
    assert graph["next"] == 1


async def _snapshots(pool, planted: Planted) -> tuple[dict, dict]:
    sql = await _sql_snapshot(pool, planted.owner, planted.span_ids)
    graph = await _graph_snapshot(pool, planted)
    _assert_planted(sql, graph)
    return sql, graph


@pytest.mark.asyncio
async def test_delete_owner_rows_leaves_the_other_owner(
    store, clean_hermes_test_db, hermes_test_dsn,
) -> None:
    _assert_ci_service_dsn(hermes_test_dsn)
    delete_owner_rows_on_pool = _delete_owner_rows_on_pool()
    await _purge_session_graph(store)
    try:
        alice = await _plant(store, OWNER_A, city="Austin", vec_seed=1)
        bob = await _plant(store, OWNER_B, city="Boston", vec_seed=2)
        alice_sql, alice_graph = await _snapshots(store.pool, alice)
        await _snapshots(store.pool, bob)

        await delete_owner_rows_on_pool(store.pool, OWNER_B)

        assert await _sql_snapshot(store.pool, alice.owner, alice.span_ids) == alice_sql
        assert await _graph_snapshot(store.pool, alice) == alice_graph
        async with store.pool.acquire() as conn:
            left = await conn.fetchval(
                "SELECT count(*) FROM conversations WHERE agent_identity = $1", OWNER_B,
            )
        assert left == 0
        assert bob.span_ids[0] not in {row[0] for row in alice_sql["conversations"]}
    finally:
        await _purge_session_graph(store)


@pytest.mark.asyncio
async def test_delete_spans_leaves_the_other_owner(
    store, clean_hermes_test_db, hermes_test_dsn,
) -> None:
    _assert_ci_service_dsn(hermes_test_dsn)
    await _purge_session_graph(store)
    try:
        alice = await _plant(store, OWNER_A, city="Austin", vec_seed=3)
        bob = await _plant(store, OWNER_B, city="Boston", vec_seed=4)
        alice_sql, alice_graph = await _snapshots(store.pool, alice)
        await _snapshots(store.pool, bob)

        assert await store.delete_spans(OWNER_B, list(alice.span_ids)) == 0
        assert await _sql_snapshot(store.pool, alice.owner, alice.span_ids) == alice_sql

        deleted = await store.delete_spans(OWNER_B, list(bob.span_ids))
        assert deleted == len(bob.span_ids)
        assert await _sql_snapshot(store.pool, alice.owner, alice.span_ids) == alice_sql
        assert await _graph_snapshot(store.pool, alice) == alice_graph
        async with store.pool.acquire() as conn:
            left = await conn.fetchval(
                "SELECT count(*) FROM conversations WHERE agent_identity = $1", OWNER_B,
            )
            alice_events = await conn.fetchval(
                "SELECT count(*) FROM work_event WHERE owner = $1", OWNER_A,
            )
        assert left == 0
        assert alice_events == 1
    finally:
        await _purge_session_graph(store)


@pytest.mark.asyncio
async def test_remove_memory_entries_leaves_the_other_owner(
    store, clean_hermes_test_db, hermes_test_dsn,
) -> None:
    _assert_ci_service_dsn(hermes_test_dsn)
    await _purge_session_graph(store)
    try:
        alice = await _plant(store, OWNER_A, city="Austin", vec_seed=5)
        bob = await _plant(store, OWNER_B, city="Boston", vec_seed=6)
        alice_sql, alice_graph = await _snapshots(store.pool, alice)
        bob_sql, _bob_graph = await _snapshots(store.pool, bob)

        await store.remove_memory_entries(OWNER_B, "memory", SHARED_NOTE)

        assert await _sql_snapshot(store.pool, alice.owner, alice.span_ids) == alice_sql
        assert await _graph_snapshot(store.pool, alice) == alice_graph
        bob_after = await _sql_snapshot(store.pool, bob.owner, bob.span_ids)
        assert bob_after["memory_entries"] == ()
        assert bob_after["conversations"] == bob_sql["conversations"]
        assert bob_after["work_event"] == bob_sql["work_event"]
        assert bob_after["claim_evidence"] == bob_sql["claim_evidence"]
    finally:
        await _purge_session_graph(store)
