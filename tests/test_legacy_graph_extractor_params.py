"""Legacy graph_extractor must not paste turn text into Cypher."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_SCRIPT = _REPO / "legacy" / "scripts" / "graph_extractor.py"
_NAME = "price is $40 and $$"


def _load():
    spec = importlib.util.spec_from_file_location("legacy_graph_extractor", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Cursor:
    def __init__(self) -> None:
        self.statements: list[tuple[str, object]] = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> bool:
        return False

    def execute(self, sql, params=None):
        self.statements.append((sql, params))

    def fetchone(self):
        return ('{"id": 7}::vertex',)

    def fetchall(self):
        return []


class _Conn:
    def __init__(self) -> None:
        self.cur = _Cursor()

    def cursor(self):
        return self.cur

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None


def _extractor():
    module = _load()
    ext = module.GraphExtractor("postgresql://unused")
    ext.conn = _Conn()
    ext.graph_name = "hermes_knowledge"
    return ext


def _cypher_calls(ext):
    return [item for item in ext.conn.cur.statements if "cypher(" in item[0]]


def test_create_vertex_binds_dollar_name():
    ext = _extractor()
    assert ext.create_vertex("Concept", {"name": _NAME}) == 7
    sql, params = _cypher_calls(ext)[0]
    assert _NAME not in sql
    assert "%s::agtype" in sql
    assert _NAME in json.loads(params[0])["name"]


def test_create_edge_binds_property_text():
    ext = _extractor()
    ext.create_edge("Mentions", 3, 4, {"note": _NAME, "source": "conversation"})
    sql, params = _cypher_calls(ext)[0]
    assert _NAME not in sql
    bound = json.loads(params[0])
    assert _NAME in bound.values()


def test_existing_label_lookup_binds_name():
    ext = _extractor()
    ext._existing_label(_NAME)
    sql, params = _cypher_calls(ext)[0]
    assert _NAME not in sql
    assert json.loads(params[0])["name"] == _NAME
