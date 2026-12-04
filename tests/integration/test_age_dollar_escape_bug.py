"""Graph writes must keep text that contains ``$`` and other special characters.

Issue #118: inlining ``age_str`` turned ``$`` into ``\\$``, which AGE rejects.
The SAVEPOINT handler logged a warning and returned None, so the relational
row survived and the vertex did not. Text is now an agtype parameter.
"""
from __future__ import annotations

import json

import pytest

from hermes_memory.config import HybridAgeConfig
from hermes_memory.ingest import Ingestor
from hermes_memory.loadgen import LoadGen
from hermes_memory.store import Store
from hermes_memory.write_outcome import LEDGER


def _assert_hermes_test_dsn(dsn: str) -> None:
    assert "hermes_test" in dsn or "_eval" in dsn, (
        f"refusing to run against non-test DSN: {dsn!r}"
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_merge_vertex_with_dollar_sign_in_name_does_not_silently_fail(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """A vertex whose name contains a plain '$' must merge successfully,
    not silently return None while logging a swallowed warning.

    This is a real-content bug, not an edge case: prices ("$5"), shell
    variables ("$HOME"), and any text with a dollar sign all hit it.
    """
    _assert_hermes_test_dsn(hermes_test_dsn)

    results = await store.merge_vertices_batched(
        [("Concept", {"name": "price is $5", "weight": 1.0})]
    )

    assert results[0] is not None, (
        "merge_vertices_batched dropped a vertex whose name contained '$'"
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_merge_vertex_without_dollar_sign_succeeds_for_contrast(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """Control: a plain name with no '$' merges fine, isolating the bug to
    the dollar-sign escaping path specifically."""
    _assert_hermes_test_dsn(hermes_test_dsn)

    results = await store.merge_vertices_batched(
        [("Concept", {"name": "no dollar here", "weight": 1.0})]
    )
    assert results[0] is not None


# Characters that showed up in live haystacks and in the issue: currency,
# shell snippets, Cypher-looking text, and the escapes age_str rewrites.
_SPECIAL_NAMES = [
    pytest.param("price is $40", id="dollar"),
    pytest.param("cost $$ and $HOME", id="dollar-dollar"),
    pytest.param("back\\slash\\path", id="backslash"),
    pytest.param("quote 'single' \"double\"", id="quotes"),
    pytest.param("line1\nline2\r\tend", id="newline"),
    pytest.param("café ☃ 漢字", id="unicode"),
    pytest.param(
        "MATCH (n) WHERE n.name = 'x' DETACH DELETE n RETURN n",
        id="cypher-ish",
    ),
    pytest.param("mix $40 $$ 'q' \\ \n café", id="mixed"),
]


def _props_dict(raw) -> dict:
    if raw is None:
        return {}
    text = str(raw).strip()
    for suffix in ("::vertex", "::edge", "::path"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    data = json.loads(text)
    if isinstance(data, dict) and "properties" in data and "label" in data:
        return data["properties"]
    return data


async def _properties_by_id(conn, label: str, vid: int) -> dict:
    """Read a label table directly so the oracle does not use age_str."""
    row = await conn.fetchrow(
        f'SELECT properties::text AS props FROM hermes_knowledge."{label}" '
        "WHERE id = $1::text::graphid",
        str(vid),
    )
    assert row is not None, f"no {label} row for id {vid}"
    return _props_dict(row["props"])


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("payload", _SPECIAL_NAMES)
async def test_merge_vertex_roundtrips_special_characters(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn, payload,
):
    """A Concept name with $, $$, slashes, quotes, newlines, unicode, or
    Cypher text must MERGE and come back unchanged. Today the SAVEPOINT
    path logs a warning and returns None."""
    _assert_hermes_test_dsn(hermes_test_dsn)
    LEDGER.reset()
    results = await store.merge_vertices_batched(
        [("Concept", {"name": payload, "weight": 1.0, "note": payload})]
    )
    assert results[0] is not None, (
        f"vertex MERGE dropped content {payload!r} "
        "(graph write returned None)"
    )
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        props = await _properties_by_id(conn, "Concept", int(results[0]))
    assert props["name"] == payload
    assert props["note"] == payload
    assert float(props["weight"]) == 1.0
    assert LEDGER.counts()["graph_degraded"] == 0
    LEDGER.reset()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_merge_turn_content_with_dollar_roundtrips_when_name_is_plain(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """Turn vertices key on turn_<id>. The dropped write is the content
    property (prices, shell snippets), not the key."""
    _assert_hermes_test_dsn(hermes_test_dsn)
    content = "budget was $40\nsee $HOME and $$\nMATCH (n) DETACH DELETE n"
    results = await store.merge_vertices_batched(
        [("Turn", {
            "name": "turn_dollar_content",
            "content": content,
            "session_id": "sess-$40",
            "weight": 1.0,
            "created_at": "2026-11-26T00:00:00+00:00",
        })]
    )
    assert results[0] is not None
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        props = await _properties_by_id(conn, "Turn", int(results[0]))
    assert props["content"] == content
    assert props["session_id"] == "sess-$40"
    assert props["created_at"] == "2026-11-26T00:00:00+00:00"
    # coalesce keeps the first weight and created_at. A later MERGE must not reset them.
    again = await store.merge_vertices_batched(
        [("Turn", {
            "name": "turn_dollar_content",
            "content": content + " $2",
            "session_id": "sess-other",
            "weight": 9.0,
            "created_at": "2099-01-01T00:00:00+00:00",
        })]
    )
    assert again[0] == results[0]
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        props = await _properties_by_id(conn, "Turn", int(again[0]))
    assert props["created_at"] == "2026-11-26T00:00:00+00:00"
    assert float(props["weight"]) == 1.0
    assert props["content"] == content + " $2"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_merge_edge_string_property_roundtrips_special_characters(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """Edge property maps go through the same string interpolation."""
    _assert_hermes_test_dsn(hermes_test_dsn)
    note = "see $40 and $$ and quote 'x' and café"
    verts = await store.merge_vertices_batched([
        ("Concept", {"name": "edge-src-plain", "weight": 1.0}),
        ("Concept", {"name": "edge-dst-plain", "weight": 1.0}),
    ])
    assert verts[0] is not None and verts[1] is not None
    src, dst = int(verts[0]), int(verts[1])
    done = await store.merge_edges_batched(
        [("Mentions", src, dst)],
        edge_props={("Mentions", src, dst): {"note": note, "weight": 1.0}},
    )
    assert done == 1
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        row = await conn.fetchrow(
            'SELECT properties::text AS props FROM hermes_knowledge."Mentions" '
            "WHERE start_id = $1::text::graphid AND end_id = $2::text::graphid",
            str(src), str(dst),
        )
    assert row is not None
    props = _props_dict(row["props"])
    assert props["note"] == note


@pytest.mark.integration
@pytest.mark.asyncio
async def test_failed_vertex_merge_counts_graph_degraded_and_keeps_sibling(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """A graph write that still fails is non-fatal to the rest of the batch
    and shows up on the write-outcome ledger, not only a warning log."""
    _assert_hermes_test_dsn(hermes_test_dsn)
    LEDGER.reset()
    results = await store.merge_vertices_batched([
        ("Concept", {"name": "sibling-kept", "weight": 1.0}),
        ("Bad Label", {"name": "dropped"}),
    ])
    assert results[0] is not None
    assert results[1] is None
    assert LEDGER.counts()["graph_degraded"] >= 1
    assert LEDGER.counts()["writes_failed"] == 0
    LEDGER.reset()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_ingest_merge_roundtrips_file_path_with_special_characters(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """Ingest has its own MERGE (not Store.merge_vertices_batched)."""
    _assert_hermes_test_dsn(hermes_test_dsn)
    path = "src/$HOME/price is $40.py"
    note = "import os\nprint('$$')\n# café"
    ing = Ingestor(config=HybridAgeConfig(), embedder=object())
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        ids = await ing._merge_batched(conn, [
            ("File", {"path": path, "language": "Python", "note": note}),
        ])
    assert ids[0] is not None, "ingest vertex MERGE dropped a path containing $"
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        props = await _properties_by_id(conn, "File", int(ids[0]))
    assert props["path"] == path
    assert props["note"] == note
    assert ing.stats.errors == 0


@pytest.mark.integration
@pytest.mark.asyncio
async def test_loadgen_merge_roundtrips_entity_name_with_dollar(
    db_pool, store: Store, clean_hermes_test_db, hermes_test_dsn,
):
    """loadgen interpolates entity names inside a raw $$ Cypher literal."""
    _assert_hermes_test_dsn(hermes_test_dsn)
    name = "lg_price_is_$40"
    chunk = "chunk-$$-'quote'"
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        try:
            await conn.execute(
                "SELECT create_vlabel('hermes_knowledge', 'Entity')"
            )
        except Exception:
            pass
        gen = LoadGen("postgres://invalid", graph_name="hermes_knowledge")
        async with conn.transaction():
            plain = await gen._merge_entity(conn, "lg_plain_control")
            vid = await gen._merge_entity(conn, name)
            assert plain is not None, "Entity label is missing; dollar case is not isolated"
            assert vid is not None, "loadgen entity MERGE dropped a name containing $"
            linked = await gen._merge_edge(conn, plain, vid, "Mentions", chunk)
        assert linked is True
        props = await _properties_by_id(conn, "Entity", vid)
    assert props["name"] == name
    async with db_pool.acquire() as conn:
        await store.load_age(conn)
        row = await conn.fetchrow(
            'SELECT properties::text AS props FROM hermes_knowledge."Mentions" '
            "WHERE start_id = $1::text::graphid AND end_id = $2::text::graphid",
            str(plain), str(vid),
        )
    assert row is not None
    assert _props_dict(row["props"])["source_chunk"] == chunk
