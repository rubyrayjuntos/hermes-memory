"""V25: per-turn graph/job lookups are index-backed (static checks, no DB).

The live checks (indexes exist after migrate, plans use them on seeded rows)
are in tests/integration/test_hot_path_indexes.py and the schema rehearsal.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
V25 = REPO / "sql" / "migrations" / "V25__age_hot_path_indexes.sql"
BUNDLE = REPO / "src" / "hermes_memory" / "_bundle" / "sql" / "migrations" / V25.name


def _sql() -> str:
    return V25.read_text()


def test_v25_is_present_and_v26_follows_it():
    versions = sorted(int(p.name[1:].split("__")[0]) for p in V25.parent.glob("V*__*.sql"))
    assert 25 in versions
    assert versions[versions.index(25) + 1:] == [26]  # V26__quantity_span.sql (Sprint 4)
    if BUNDLE.exists():  # build output (gitignored); stale copies would ship old SQL
        assert BUNDLE.read_text() == _sql()


def test_runtime_labels_are_created_when_missing_so_a_fresh_age_db_works():
    sql = _sql()
    for kind, label in (("v", "Turn"), ("v", "Session"), ("v", "Concept"),
                        ("e", "NEXT"), ("e", "IN_SESSION"), ("e", "ABOUT")):
        stmt = f"PERFORM create_{kind}label('hermes_knowledge', '{label}');"
        assert stmt in sql, stmt
        line = next(ln for ln in sql.splitlines() if stmt in ln)
        assert "EXCEPTION WHEN duplicate_object THEN NULL" in line
        assert "already exists" in line


def test_every_create_index_is_idempotent():
    sql = _sql()
    creates = re.findall(r"CREATE INDEX[^;']*", sql)
    assert creates
    assert all("IF NOT EXISTS" in c for c in creates), creates


def test_vertex_id_expression_matches_what_age_compiles_for_id_v_eq_x():
    # AGE 1.6 plan for MATCH (a) WHERE id(a) = X:
    #   age_id(_agtype_build_vertex(id, _label_name('<graph oid>'::oid, id), properties)) = X
    sql = _sql()
    assert ("(ag_catalog.age_id(ag_catalog._agtype_build_vertex(id, "
            "'\n            'ag_catalog._label_name(%s::oid, id), properties)))") in sql
    assert "'idx_' || lower(lbl) || '_vid'" in sql
    assert "kind = 'v' AND name <> '_ag_label_vertex'" in sql


def test_edge_labels_get_start_end_and_id_indexes():
    sql = _sql()
    assert "kind = 'e' AND name <> '_ag_label_edge'" in sql
    for suffix, col in (("_start", "start_id"), ("_end", "end_id"), ("_id", "id")):
        assert f"'idx_' || lower(lbl) || '{suffix}'" in sql
        assert f"USING BTREE ({col})" in sql


def test_job_claim_and_conversation_lookups_get_matching_indexes():
    sql = _sql()
    assert re.search(r"idx_durable_job_live_attempts ON durable_job \(kind, attempts\)\s+"
                     r"WHERE status IN \('pending', 'leased', 'retryable'\)", sql)
    assert "idx_conversations_owner_session_ts\n    ON conversations (agent_identity, session_id, ts, id)" in sql
