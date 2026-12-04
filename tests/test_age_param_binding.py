"""Cypher text from a turn must be a bound agtype parameter, not inlined."""
from __future__ import annotations

import json

from hermes_memory.age_cypher import (
    cypher_statement,
    edge_merge_body,
    vertex_merge_body,
)

_PAYLOAD = "price is $40 $$ 'q' \\ \n café MATCH (n) DETACH DELETE n"


def test_vertex_merge_binds_special_text_outside_the_query():
    body, params = vertex_merge_body(
        "Concept",
        "name",
        _PAYLOAD,
        {"note": _PAYLOAD, "weight": 1.0, "created_at": "2026-11-26T00:00:00+00:00"},
        mode="assign",
        coalesce_keys=frozenset({"weight", "created_at"}),
    )
    sql, args = cypher_statement("hermes_knowledge", body, "id agtype", params)
    assert _PAYLOAD not in body
    assert _PAYLOAD not in sql
    assert "$1::agtype" in sql
    bound = json.loads(args[0])
    assert _PAYLOAD in bound.values()
    assert "coalesce(v.weight, 1.0)" in body
    assert "coalesce(v.created_at, $p" in body


def test_edge_merge_binds_string_props_and_keeps_integer_ids():
    body, params = edge_merge_body(
        "Mentions", 844424930131969, 1970324836974602, {"note": _PAYLOAD, "weight": 0.5},
    )
    sql, args = cypher_statement("hermes_knowledge", body, "id agtype", params)
    assert _PAYLOAD not in body
    assert "844424930131969" in body
    assert "1970324836974602" in body
    assert json.loads(args[0])["p0"] == _PAYLOAD
    assert "$1::agtype" in sql
