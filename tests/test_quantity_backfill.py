"""scripts/quantity_backfill.py refuses every non-eval target (no database needed)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from scripts.quantity_backfill import check_eval_dsn, turn_rows


@pytest.mark.parametrize("dsn", [
    "postgres://hermes@127.0.0.1:5452/hermes_memory_installed",
    "postgres://hermes@127.0.0.1:5450/hermes_test",
    "postgres://hermes@127.0.0.1:5452/anything_eval",  # installed port, whatever the name
    "postgres://hermes@127.0.0.1:5450/x_eval",
    "postgres://hermes@127.0.0.1:5453/hermes_memory",
    "postgres://hermes@127.0.0.1:5453/evaluation",
])
def test_refuses_non_eval_targets(dsn):
    with pytest.raises(SystemExit):
        check_eval_dsn(dsn)


@pytest.mark.parametrize("dsn", [
    "postgres://hermes@127.0.0.1:5453/hermes_memory_eval_lme500_v25",
    "postgres://hermes@127.0.0.1:5462/sprint4_eval",
])
def test_accepts_eval_targets(dsn):
    check_eval_dsn(dsn)


def test_only_authored_segments_are_read():
    ts = datetime(2026, 3, 14, tzinfo=timezone.utc)
    fence = "\x60\x60\x60"
    text = f"I spent $15 on coffee.\n{fence}\nWorker spent $99 on logs\n{fence}\n"
    segs = turn_rows(text, ts)
    amounts = [r["amount"] for _, _, rows in segs for r in rows]
    assert [int(a) for a in amounts] == [15]
