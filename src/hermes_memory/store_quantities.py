"""quantity_span writer and the owner-scoped SQL aggregate (Sprint 4, ROADMAP item 5).

Spec: docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md sections 3.2, 3.4.

The writer runs on the caller's connection and transaction (the rules publish,
after the fence check), so a failed statement rolls the quantity rows back
with the claim evidence. Every read is owner-scoped, parameterized, and
limited to live rows. No raw turn text is stored or logged: a row holds typed
fields, a bounded redacted summary, and the SHA-256 of that summary.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Sequence

from .quantities import (
    MINUTES_PER,
    QUANTITY_EXTRACTOR,
    AggregateQuery,
    AggregateResult,
)
from .store_claims import RULES_EXTRACTOR, record_rule_claims_on_conn, span_info
from .versions import QUANTITY_RULES_VERSION, RULES_VERSION

_INSERT_EVENT = """
INSERT INTO quantity_span (owner, span_id, session_id, slice_start, item_canon, count_value, amount,
                           unit, currency, event_date, summary, slice_hash, extractor,
                           extractor_version, event_time)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
ON CONFLICT DO NOTHING
RETURNING id
"""
_ITEM_MATCH = "string_to_array(item_canon, ' ') && $2::text[]"


async def write_quantities_on_conn(conn, span_id: int, rows: Sequence[dict], *,
                                   extractor: str = QUANTITY_EXTRACTOR,
                                   version: str = QUANTITY_RULES_VERSION,
                                   seg_start: Optional[int] = None,
                                   seg_end: Optional[int] = None) -> dict[str, int]:
    """Write one span's quantities on the caller's transaction. Returns counts only (no text).

    Event rows go to quantity_span (idempotent under uq_quantity_span_event).
    Older-version live rows of the same span and extractor are withdrawn first
    (re-extraction supersedes, v0.5.1 section 5.2.5). State rows become claims
    on the attribute entity with the amount_is / count_is functional verbs.
    Only user turns write anything.
    """
    out = {"added": 0, "withdrawn": 0, "states": 0}
    info = await span_info(conn, span_id)
    if info.role != "user":
        return out
    status = await conn.execute(
        "UPDATE quantity_span SET state = 'withdrawn' WHERE owner = $1 AND span_id = $2 "
        "AND extractor = $3 AND extractor_version <> $4 AND state = 'live'",
        info.owner, int(span_id), extractor, version)
    out["withdrawn"] = int(str(status).split()[-1])
    base = int(seg_start or 0)
    for r in rows:
        if r.get("kind") != "event":
            continue
        new_id = await conn.fetchval(
            _INSERT_EVENT, info.owner, int(span_id), info.session_id, base + int(r["slice_start"]),
            r["item_canon"], r.get("count_value"), r.get("amount"), r.get("unit"), r.get("currency"),
            r.get("event_date"), r["summary"], r["slice_hash"], extractor, version, info.ts)
        if new_id is not None:
            out["added"] += 1
    states = [{"subject": r["subject"], "verb": r["verb"], "object": r["object"], "polarity": "positive"}
              for r in rows if r.get("kind") == "state"]
    if states:
        ids = await record_rule_claims_on_conn(conn, span_id, states, RULES_EXTRACTOR, RULES_VERSION,
                                               seg_start=seg_start, seg_end=seg_end)
        out["states"] = len(ids)
    return out


def _empty(query: AggregateQuery, unit: Optional[str]) -> AggregateResult:
    return AggregateResult(route=query.route, item=query.item, value=None, unit=unit, rows=0)


def _as_date(d: Any, ts: Any) -> Optional[date]:
    if d is not None:
        return d
    if isinstance(ts, datetime):
        return ts.astimezone(timezone.utc).date()
    return None


class StoreQuantitiesMixin:
    """Pool-holding read path for the prefetch aggregate."""

    pool: Any

    async def aggregate_quantities(self, owner: str, query: AggregateQuery) -> AggregateResult:
        async with self.pool.acquire() as conn:
            return await aggregate_quantities_on_conn(conn, owner, query)


async def aggregate_quantities_on_conn(conn, owner: str, query: AggregateQuery) -> AggregateResult:
    """One owner-scoped aggregate over live rows. A miss is an empty result, never a zero."""
    route = query.route
    tokens = list(query.item_tokens)
    if route == "count":
        if not tokens:
            return _empty(query, "count")
        row = await conn.fetchrow(
            f"SELECT SUM(count_value) AS v, count(*) AS n, array_agg(span_id ORDER BY span_id) AS spans "
            f"FROM quantity_span WHERE owner = $1 AND state = 'live' AND count_value IS NOT NULL "
            f"AND {_ITEM_MATCH}", owner, tokens)
        return _result(query, row, "count")
    if route == "sum" and query.unit_class == "money":
        if not tokens:
            return _empty(query, "usd")
        row = await conn.fetchrow(
            f"SELECT SUM(amount) AS v, count(*) AS n, array_agg(span_id ORDER BY span_id) AS spans "
            f"FROM quantity_span WHERE owner = $1 AND state = 'live' AND unit = 'usd' AND currency = 'USD' "
            f"AND amount IS NOT NULL AND {_ITEM_MATCH}", owner, tokens)
        return _result(query, row, "usd")
    if route == "sum" and query.unit_class == "duration":
        target = query.target_unit or "hour"
        if not tokens:
            return _empty(query, target)
        row = await conn.fetchrow(
            f"SELECT SUM(amount * CASE unit WHEN 'minute' THEN 1 WHEN 'hour' THEN 60 WHEN 'day' THEN 1440 "
            f"WHEN 'week' THEN 10080 END) AS v, count(*) AS n, array_agg(span_id ORDER BY span_id) AS spans, "
            f"max(CASE unit WHEN 'minute' THEN 1 WHEN 'hour' THEN 60 WHEN 'day' THEN 1440 "
            f"WHEN 'week' THEN 10080 END) AS largest "
            f"FROM quantity_span WHERE owner = $1 AND state = 'live' "
            f"AND unit IN ('minute', 'hour', 'day', 'week') AND amount IS NOT NULL AND {_ITEM_MATCH}",
            owner, tokens)
        if query.target_unit is None and row is not None and row["largest"] is not None:
            # "how long ... in total" names no unit: report in the largest unit the rows used.
            target = next(u for u, per in MINUTES_PER.items() if per == row["largest"])
        res = _result(query, row, target)
        if res.value is None:
            return res
        return AggregateResult(route, query.item, res.value / MINUTES_PER[target], target, res.rows, res.span_ids)
    if route == "date_diff":
        target = query.target_unit or "day"
        if len(query.items) != 2 or not all(query.items):
            return _empty(query, target)
        found = []
        for item in query.items:
            r = await conn.fetchrow(
                f"SELECT span_id, event_date, event_time FROM quantity_span WHERE owner = $1 AND state = 'live' "
                f"AND {_ITEM_MATCH} ORDER BY COALESCE(event_date, event_time::date), id LIMIT 1",
                owner, list(item))
            if r is None:
                return _empty(query, target)
            found.append((int(r["span_id"]), _as_date(r["event_date"], r["event_time"])))
        (s1, d1), (s2, d2) = found
        if d1 is None or d2 is None:
            return _empty(query, target)
        days = Decimal(abs((d2 - d1).days))
        value = days / Decimal(7) if target == "week" else days
        return AggregateResult(route, query.item, value, "week" if target == "week" else "day", 2, (s1, s2))
    if route == "latest":
        if not tokens:
            return _empty(query, None)
        verbs = ["amount_is"] if query.unit_class == "money" else ["count_is", "amount_is"]
        r = await conn.fetchrow(
            "SELECT c.amount, c.unit, c.span_id FROM claims c JOIN entity e "
            "ON e.owner = c.owner AND e.id = c.subject_id "
            "WHERE c.owner = $1 AND c.verb = ANY($3::text[]) AND c.status = 'grounded' "
            "AND c.valid_to IS NULL AND c.amount IS NOT NULL "
            "AND string_to_array(e.name_norm, ' ') && $2::text[] "
            "ORDER BY c.valid_from DESC NULLS LAST, c.claim_id DESC LIMIT 1", owner, tokens, verbs)
        if r is None:
            return _empty(query, None)
        return AggregateResult(route, query.item, r["amount"], r["unit"], 1, (int(r["span_id"]),))
    return _empty(query, None)


def _result(query: AggregateQuery, row, unit: str) -> AggregateResult:
    if row is None or not row["n"] or row["v"] is None:
        return _empty(query, unit)
    spans = tuple(dict.fromkeys(int(s) for s in (row["spans"] or [])))
    return AggregateResult(query.route, query.item, row["v"], unit, int(row["n"]), spans)
