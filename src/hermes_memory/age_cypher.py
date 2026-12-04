"""Safe AGE/Cypher string helpers (property-test surface P1/P2).

These live outside ``store.Store`` so ingest, loadgen, and tests can quote
Cypher without importing the data-access class.

Untrusted text is bound as an agtype parameter map (``cypher(graph, $tag$query$tag$, $1::agtype)``).
AGE 1.6 requires that third argument to be a prepared-statement parameter, and
its string grammar rejects ``\\$``. Inlining ``$`` as ``\\$`` makes ``cypher()``
raise ``InvalidEscapeSequenceError`` and the SAVEPOINT path drops the write.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Iterator, Mapping

logger = logging.getLogger("hybrid_age.age_cypher")

_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def age_str(value: Any) -> str:
    """Escape a Python value as a Cypher string literal.

    Guarantees no unescaped ``'`` or ``\\`` survives from the input.
    Non-string values are str()-ed first; None becomes ``null`` (unquoted).

    ``$`` is left as a literal character. AGE rejects ``\\$`` as an escape
    (``InvalidEscapeSequenceError``). A value containing ``$$`` cannot close
    the outer SQL dollar-quote: ``cypher_dollar_quote`` picks a tag that does
    not occur in the body. Prefer ``cypher_statement`` for text that came
    from a turn, a path, or a label — that path never inlines the text.
    """
    if value is None:
        return "null"
    s = str(value)
    s = s.replace("\\", "\\\\")
    s = s.replace("'", "\\'")
    s = s.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return f"'{s}'"


def _pick_cypher_dollar_tag(body: str) -> str:
    """Pick a ``$tag$`` that does not collide with ``body``."""
    if "$$" not in body:
        return "$$"
    for i in range(10000):
        tag = f"$cy{i}$"
        if tag not in body:
            return tag
    raise ValueError("cypher body contains too many colliding dollar-quote tags")


def cypher_dollar_quote(body: str) -> str:
    """Wrap ``body`` in a safe dollar-quote tag."""
    tag = _pick_cypher_dollar_tag(body)
    return f"{tag}{body}{tag}"


def cypher_call(graph: str, body: str, *, with_params: bool = False) -> str:
    """Return ``cypher('graph', $tag$body$tag$)`` with safe quoting.

    ``with_params=True`` appends ``$1::agtype``. AGE rejects a literal for
    that argument; the caller must pass the JSON map as a bound parameter.
    """
    validate_graph_name(graph)
    quoted = cypher_dollar_quote(body)
    if with_params:
        return f"cypher('{graph}', {quoted}, $1::agtype)"
    return f"cypher('{graph}', {quoted})"


def cypher_value(params: Dict[str, Any], value: Any) -> str:
    """Cypher expression for one property value.

    Bools, ints, and floats stay bare literals (same text as before, and
    graph ids stay exact integers). Strings and other objects are bound
    into ``params`` so ``$``, quotes, and backslashes never enter the query.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    key = f"p{len(params)}"
    params[key] = value if isinstance(value, str) else str(value)
    return f"${key}"


def _safe_prop_items(
    properties: Mapping[str, Any], *, skip_none: bool,
) -> Iterator[tuple[str, Any]]:
    for key, val in properties.items():
        if not _SAFE_IDENT.match(key or ""):
            logger.warning("skipping invalid property key %r", key)
            continue
        if val is None and skip_none:
            continue
        yield key, val


def vertex_merge_body(
    label: str,
    key_prop: str,
    key_value: Any,
    non_key: Mapping[str, Any],
    *,
    mode: str,
    coalesce_keys: frozenset[str] = frozenset(),
) -> tuple[str, Dict[str, Any]]:
    """MERGE on one key, then SET the other properties from parameters.

    ``mode='assign'`` is the store path (``coalesce`` for weight/created_at).
    ``mode='plus'`` is ingest/loadgen (``SET v += {map}``, None dropped).
    """
    safe_label = check_label(label)
    if not _SAFE_IDENT.match(key_prop or ""):
        raise ValueError(f"invalid AGE property key: {key_prop!r}")
    params: Dict[str, Any] = {}
    lines = [
        f"MERGE (v:{safe_label} {{{key_prop}: {cypher_value(params, key_value)}}})"
    ]
    if mode == "plus":
        items = list(_safe_prop_items(non_key, skip_none=True))
        if items:
            body = ", ".join(f"{key}: {cypher_value(params, val)}" for key, val in items)
            lines.append(f"SET v += {{{body}}}")
    elif mode == "assign":
        parts = []
        for key, val in _safe_prop_items(non_key, skip_none=False):
            expr = cypher_value(params, val)
            if key in coalesce_keys:
                parts.append(f"v.{key} = coalesce(v.{key}, {expr})")
            else:
                parts.append(f"v.{key} = {expr}")
        if parts:
            lines.append("SET " + ", ".join(parts))
    else:
        raise ValueError(f"unknown vertex merge mode: {mode!r}")
    lines.append("RETURN id(v)")
    return "\n".join(lines), params


def edge_merge_body(
    label: str,
    src: int,
    dst: int,
    props: Mapping[str, Any] | None = None,
) -> tuple[str, Dict[str, Any]]:
    """MATCH endpoints by integer id, MERGE the edge, SET string props via params."""
    safe_label = check_label(label)
    params: Dict[str, Any] = {}
    extra = ""
    items = list(_safe_prop_items(props or {}, skip_none=True))
    if items:
        body = ", ".join(f"{key}: {cypher_value(params, val)}" for key, val in items)
        extra = f" SET e += {{{body}}}"
    cypher = (
        f"MATCH (a), (b) WHERE id(a) = {int(src)} AND id(b) = {int(dst)} "
        f"MERGE (a)-[e:{safe_label}]->(b){extra} RETURN id(e)"
    )
    return cypher, params


def cypher_statement(
    graph: str,
    body: str,
    columns: str,
    params: Mapping[str, Any] | None = None,
) -> tuple[str, tuple[Any, ...]]:
    """SQL plus bound args. Params are one JSON object cast to agtype."""
    if params:
        sql = f"SELECT * FROM {cypher_call(graph, body, with_params=True)} AS ({columns})"
        return sql, (json.dumps(dict(params), ensure_ascii=False),)
    sql = f"SELECT * FROM {cypher_call(graph, body)} AS ({columns})"
    return sql, ()


_pick_dollar_tag = _pick_cypher_dollar_tag


def age_props(properties: Dict[str, Any]) -> str:
    """Render a dict as a Cypher property map."""
    parts = []
    for key, val in properties.items():
        if val is None:
            continue
        if not _SAFE_IDENT.match(key or ""):
            logger.warning("age_props: skipping invalid property key %r", key)
            continue
        if isinstance(val, bool):
            parts.append(f"{key}: {str(val).lower()}")
        elif isinstance(val, (int, float)):
            parts.append(f"{key}: {val}")
        else:
            parts.append(f"{key}: {age_str(val)}")
    return "{" + ", ".join(parts) + "}"


def check_label(label: str) -> str:
    """Validate a Cypher label against the safe-identifier pattern."""
    if not _SAFE_IDENT.match(label or ""):
        raise ValueError(f"invalid AGE label: {label!r}")
    return label


def validate_graph_name(graph: str) -> str:
    """Validate a graph name for safe interpolation into cypher('...', $$...$$)."""
    if not _SAFE_IDENT.match(graph or ""):
        raise ValueError(f"invalid AGE graph name: {graph!r}")
    return graph


_check_label = check_label


def savepoint_name(prefix: str, idx: int) -> str:
    """Build a SQL savepoint identifier (public API)."""
    return f"sp_{prefix}_{idx}"


_savepoint_name = savepoint_name
