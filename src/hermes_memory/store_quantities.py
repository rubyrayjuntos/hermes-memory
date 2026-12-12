"""quantity_span writer and the owner-scoped SQL aggregate (Sprint 4, ROADMAP item 5).

Spec: docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md sections 3.2, 3.4.

The writer runs on the caller's connection and transaction (the rules publish,
after the fence check), so a failed statement rolls the quantity rows back
with the claim evidence. Every read is owner-scoped, parameterized, and
limited to live rows. No raw turn text is stored or logged: a row holds typed
fields, a bounded redacted summary, and the SHA-256 of that summary.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Sequence

from .quantities import (
    MINUTES_PER,
    QUANTITY_EXTRACTOR,
    AggregateQuery,
    AggregateResult,
    collapse_restatements,
    event_date_from_turn,
)
from .reception import normalize_surface
from .store_claims import RULES_EXTRACTOR, record_rule_claims_on_conn, span_info
from .versions import QUANTITY_RULES_VERSION, RULES_VERSION

_INSERT_EVENT = """
INSERT INTO quantity_span (owner, span_id, session_id, slice_start, item_canon, count_value, amount,
                           unit, currency, event_date, summary, slice_hash, extractor,
                           extractor_version, event_time, mention)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)
ON CONFLICT DO NOTHING
RETURNING id
"""
_ITEM_MATCH = "string_to_array(item_canon, ' ') && $2::text[]"
# Candidate rows: the item shares a token, or the stored summary does (scored again in Python:
# one item token, or two distinct summary tokens). Bounded per owner.
_CANDIDATES = (
    "SELECT span_id, item_canon, summary, count_value, amount, unit, mention, event_date, event_time, "
    "string_to_array(item_canon, ' ') && $2::text[] AS item_hit "
    "FROM quantity_span WHERE owner = $1 AND state = 'live' AND {unit_sql} "
    "AND (string_to_array(item_canon, ' ') && $2::text[] "
    "OR regexp_split_to_array(lower(summary), '[^a-z0-9]+') && $2::text[]) "
    "ORDER BY event_time, id")
_UNIT_SQL = {
    "count": "count_value IS NOT NULL",
    "money": "unit = 'usd' AND currency = 'USD' AND amount IS NOT NULL",
    "duration": "unit IN ('minute', 'hour', 'day', 'week') AND amount IS NOT NULL",
}
_TURN_K = 12


def _stem(tok: str) -> str:
    return tok[:-1] if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss") else tok


_WORD = re.compile(r"[a-z0-9]+")


def _matches(row, tokens: set[str]) -> bool:
    if row["item_hit"]:
        return True
    summary = set(_WORD.findall((row["summary"] or "").lower()))
    return len({_stem(t) for t in summary & tokens}) >= 2


async def _matched_rows(conn, owner: str, tokens: list[str], unit_class: str) -> list[dict]:
    rows = await conn.fetch(_CANDIDATES.format(unit_sql=_UNIT_SQL[unit_class]), owner, tokens)
    wanted = set(tokens)
    return collapse_restatements([dict(r) for r in rows if _matches(r, wanted)])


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
            r.get("event_date"), r["summary"], r["slice_hash"], extractor, version, info.ts,
            r.get("mention") or "event")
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

    async def date_diff_from_turns(self, owner: str, query: AggregateQuery,
                                   vec_literals: Sequence[str]) -> AggregateResult:
        async with self.pool.acquire() as conn:
            return await date_diff_from_turns_on_conn(conn, owner, query, vec_literals)


async def aggregate_quantities_on_conn(conn, owner: str, query: AggregateQuery) -> AggregateResult:
    """One owner-scoped aggregate over live rows. A miss is an empty result, never a zero."""
    route = query.route
    tokens = list(query.item_tokens)
    if route == "count":
        if not tokens:
            return _empty(query, "count")
        kept = await _matched_rows(conn, owner, tokens, "count")
        return _sum_result(query, kept, "count", lambda r: r["count_value"])
    if route == "sum" and query.unit_class == "money":
        if not tokens:
            return _empty(query, "usd")
        kept = await _matched_rows(conn, owner, tokens, "money")
        return _sum_result(query, kept, "usd", lambda r: r["amount"])
    if route == "sum" and query.unit_class == "duration":
        target = query.target_unit or "hour"
        if not tokens:
            return _empty(query, target)
        kept = await _matched_rows(conn, owner, tokens, "duration")
        if not kept:
            return _empty(query, target)
        if query.target_unit is None:
            # "how long ... in total" names no unit: report in the largest unit the rows used.
            target = max((r["unit"] for r in kept), key=lambda u: MINUTES_PER[u])
        minutes = _sum_result(query, kept, target, lambda r: r["amount"] * MINUTES_PER[r["unit"]])
        if minutes.value is None:
            return minutes
        return AggregateResult(route, query.item, minutes.value / MINUTES_PER[target], target, minutes.rows,
                               minutes.span_ids)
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


def _sum_result(query: AggregateQuery, kept: list[dict], unit: str, value_of) -> AggregateResult:
    if not kept:
        return _empty(query, unit)
    total = sum((Decimal(value_of(r)) for r in kept), Decimal(0))
    spans = tuple(dict.fromkeys(int(r["span_id"]) for r in kept))
    return AggregateResult(query.route, query.item, total, unit, len(kept), spans)


async def date_diff_from_turns_on_conn(conn, owner: str, query: AggregateQuery,
                                       vec_literals: Sequence[str]) -> AggregateResult:
    """date_diff from the two named events' own turns (spec 3.4), not only turns with a number.

    For each event phrase: owner-scoped ANN over that owner's user turns (top 12), then the
    candidate that shares the most event tokens (at least one; ties keep the nearer turn). Its
    date is a date phrase in the sentence naming the event, else the turn's timestamp. Turn
    text is read in memory only; nothing is stored or logged.
    """
    target = query.target_unit or "day"
    if len(query.items) != 2 or len(vec_literals) != 2:
        return _empty(query, target)
    found: list[tuple[int, date]] = []
    async with conn.transaction():
        await conn.execute("SET LOCAL hnsw.ef_search = 100")
        await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        for tokens, vec in zip(query.items, vec_literals):
            rows = await conn.fetch(
                "SELECT id, content, ts FROM conversations WHERE agent_identity = $1 AND role = 'user' "
                "AND embedding IS NOT NULL ORDER BY embedding <=> $2::vector LIMIT $3", owner, vec, _TURN_K)
            wanted = set(tokens)
            best, best_score = None, 0
            for r in rows:
                score = len({_stem(t) for t in wanted & set(normalize_surface(r["content"] or "").split())})
                if score > best_score:
                    best, best_score = r, score
            if best is None:
                return _empty(query, target)
            ts = best["ts"]
            anchor = ts if isinstance(ts, datetime) else datetime.now(timezone.utc)
            found.append((int(best["id"]), event_date_from_turn(best["content"] or "", tokens, anchor=anchor)))
    (s1, d1), (s2, d2) = found
    days = Decimal(abs((d2 - d1).days))
    value = days / Decimal(7) if target == "week" else days
    return AggregateResult(query.route, query.item, value, "week" if target == "week" else "day", 2, (s1, s2))


def _result(query: AggregateQuery, row, unit: str) -> AggregateResult:
    if row is None or not row["n"] or row["v"] is None:
        return _empty(query, unit)
    spans = tuple(dict.fromkeys(int(s) for s in (row["spans"] or [])))
    return AggregateResult(query.route, query.item, row["v"], unit, int(row["n"]), spans)
