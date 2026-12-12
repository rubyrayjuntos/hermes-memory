#!/usr/bin/env python3
"""Rules backfill of typed quantity rows into an *_eval database only (Sprint 4, ROADMAP item 5).

Reads stored user turns, runs the same pure rules the live rules publish runs
(hermes_memory.quantities.extract_quantities on authored segments), and writes
quantity_span rows and amount_is / count_is state claims through
hermes_memory.store_quantities.write_quantities_on_conn. One transaction per
turn. Idempotent: a second run adds nothing (uq_quantity_span_event).

Refuses any DSN whose database name has no _eval segment, and ports 5450 and
5452 (hermes_test and the installed database), whatever the name says.
Prints and writes counts only: no turn text, no summaries, no owner ids.

  python scripts/quantity_backfill.py --dsn "$EVAL_DSN" --out stats.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from hermes_memory.quantities import WORD_NUMBERS, extract_quantities  # noqa: E402
from hermes_memory.store_quantities import write_quantities_on_conn  # noqa: E402
from hermes_memory.turn_filter import segment_turn  # noqa: E402
from hermes_memory.versions import QUANTITY_RULES_VERSION  # noqa: E402

FORBIDDEN_PORTS = (5450, 5452)
_EVAL_SEGMENT = re.compile(r"(^|_)eval($|_)")
# Cheap prefilter: a turn with no digit, no "$", and no count word cannot match a rule.
_MAYBE = re.compile(r"[\d$]|\b(?:once|twice|thrice|" + "|".join(WORD_NUMBERS) + r")\b", re.IGNORECASE)


def check_eval_dsn(dsn: str) -> None:
    """Raise SystemExit unless the DSN names an *_eval database on an allowed port."""
    parsed = urlparse(dsn)
    name = (parsed.path or "").lstrip("/")
    if not _EVAL_SEGMENT.search(name):
        raise SystemExit(f"refusing: database name must have an _eval segment (got {name!r})")
    if parsed.port in FORBIDDEN_PORTS:
        raise SystemExit(f"refusing: port {parsed.port} is hermes_test or the installed database")


def turn_rows(content: str, ts) -> list[tuple[int, int, list[dict]]]:
    """(seg_start, seg_end, rows) for each authored segment with at least one quantity."""
    out = []
    for seg in segment_turn(content or ""):
        if seg.kind != "authored":
            continue
        rows = extract_quantities(content[seg.start:seg.end], anchor=ts)
        if rows:
            out.append((seg.start, seg.end, rows))
    return out


async def backfill(dsn: str, *, batch: int = 2000, limit: int | None = None) -> dict:
    import asyncpg

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    stats: Counter = Counter()
    units: Counter = Counter()
    t0 = time.perf_counter()
    last = 0
    try:
        async with pool.acquire() as conn:
            head = await conn.fetchval("SELECT to_regclass('public.quantity_span')")
            if head is None:
                raise SystemExit("refusing: quantity_span missing; migrate this eval database to V26 first")
        while True:
            async with pool.acquire() as conn:
                turns = await conn.fetch(
                    "SELECT id, content, ts FROM conversations WHERE role = 'user' AND id > $1 "
                    "ORDER BY id LIMIT $2", last, batch)
            if not turns:
                break
            for t in turns:
                last = int(t["id"])
                stats["user_turns_scanned"] += 1
                content = t["content"] or ""
                if not _MAYBE.search(content):
                    continue
                segs = turn_rows(content, t["ts"])
                if not segs:
                    continue
                stats["turns_with_quantities"] += 1
                async with pool.acquire() as conn:
                    async with conn.transaction():
                        for seg_start, seg_end, rows in segs:
                            diff = await write_quantities_on_conn(
                                conn, last, rows, seg_start=seg_start, seg_end=seg_end)
                            stats["event_rows_added"] += diff["added"]
                            stats["event_rows_withdrawn"] += diff["withdrawn"]
                            stats["state_claims_written"] += diff["states"]
                            for r in rows:
                                units[f"{r['kind']}:{r.get('unit')}"] += 1
                if limit is not None and stats["user_turns_scanned"] >= limit:
                    break
            if limit is not None and stats["user_turns_scanned"] >= limit:
                break
        async with pool.acquire() as conn:
            stats["quantity_span_live_rows"] = int(await conn.fetchval(
                "SELECT count(*) FROM quantity_span WHERE state = 'live'"))
            stats["owners_with_rows"] = int(await conn.fetchval(
                "SELECT count(DISTINCT owner) FROM quantity_span WHERE state = 'live'"))
            stats["state_claims_current"] = int(await conn.fetchval(
                "SELECT count(*) FROM claims WHERE verb IN ('amount_is', 'count_is') "
                "AND status = 'grounded' AND valid_to IS NULL"))
    finally:
        await pool.close()
    return {
        "extractor_version": QUANTITY_RULES_VERSION,
        "seconds": round(time.perf_counter() - t0, 1),
        **dict(sorted(stats.items())),
        "rows_by_kind_unit": dict(sorted(units.items())),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dsn", required=True, help="an *_eval database DSN (never printed)")
    ap.add_argument("--out", type=Path, help="write the counts JSON here")
    ap.add_argument("--batch", type=int, default=2000)
    ap.add_argument("--limit", type=int, default=None, help="stop after this many user turns")
    args = ap.parse_args(argv)
    check_eval_dsn(args.dsn)
    result = asyncio.run(backfill(args.dsn, batch=args.batch, limit=args.limit))
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
