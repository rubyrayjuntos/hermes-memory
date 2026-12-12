"""V26: quantity_span table, claims measure columns, amount_is/count_is verbs (static, no DB).

Live checks (table and indexes exist after migrate, NULLS NOT DISTINCT retry,
cascade, owner isolation) are in tests/integration/test_quantity_span.py and
the schema rehearsal (scripts/ci_schema_rehearsal.py).
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
V26 = REPO / "sql" / "migrations" / "V26__quantity_span.sql"
BUNDLE = REPO / "src" / "hermes_memory" / "_bundle" / "sql" / "migrations" / V26.name


def _sql() -> str:
    return V26.read_text()


def _code() -> str:
    """SQL with -- comments removed, so prose cannot satisfy an assertion."""
    return "\n".join(line.split("--", 1)[0] for line in _sql().splitlines())


def test_v26_is_the_next_core_migration():
    versions = sorted(int(p.name[1:].split("__")[0]) for p in V26.parent.glob("V*__*.sql"))
    assert versions[-1] == 26
    assert versions[-2] == 25
    if BUNDLE.exists():  # build output (gitignored); stale copies would ship old SQL
        assert BUNDLE.read_text() == _sql()


def test_event_unique_index_is_nulls_not_distinct_and_partial_on_live():
    code = re.sub(r"\s+", " ", _code())
    m = re.search(r"CREATE UNIQUE INDEX IF NOT EXISTS uq_quantity_span_event ON quantity_span \(([^)]*)\) "
                  r"NULLS NOT DISTINCT WHERE state = 'live'", code)
    assert m, "uq_quantity_span_event must be NULLS NOT DISTINCT and partial on live rows"
    cols = [c.strip() for c in m.group(1).split(",")]
    assert cols == ["owner", "span_id", "slice_start", "extractor", "extractor_version", "item_canon",
                    "count_value", "amount", "unit", "currency", "event_date"]


def test_span_fk_is_owner_composite_and_cascades():
    code = re.sub(r"\s+", " ", _code())
    assert ("FOREIGN KEY (owner, span_id) REFERENCES conversations (agent_identity, id) ON DELETE CASCADE"
            in code)


def test_no_raw_text_column_only_bounded_summary_and_hash():
    code = _code()
    assert "summary TEXT NOT NULL CHECK (char_length(summary) <= 160)" in code
    assert "slice_hash TEXT NOT NULL CHECK (slice_hash ~ '^[0-9a-f]{64}$')" in code
    for banned in ("content TEXT", "raw_text", "turn_text", "body TEXT"):
        assert banned not in code


def test_kind_and_state_are_closed():
    code = _code()
    assert "kind TEXT NOT NULL DEFAULT 'event' CHECK (kind = 'event')" in code
    assert "state TEXT NOT NULL DEFAULT 'live' CHECK (state IN ('live', 'withdrawn'))" in code


def test_lookup_indexes_are_partial_on_live():
    code = re.sub(r"\s+", " ", _code())
    assert ("CREATE INDEX IF NOT EXISTS idx_quantity_span_item ON quantity_span (owner, item_canon, state) "
            "WHERE state = 'live'") in code
    assert ("CREATE INDEX IF NOT EXISTS idx_quantity_span_event_date ON quantity_span (owner, event_date) "
            "WHERE state = 'live'") in code


def test_claims_gets_nullable_measure_columns():
    code = _code()
    for col, typ in (("amount", "NUMERIC"), ("unit", "TEXT"), ("currency", "TEXT")):
        assert f"ALTER TABLE claims ADD COLUMN IF NOT EXISTS {col} {typ};" in code


def test_two_functional_verbs_are_seeded_idempotently():
    code = re.sub(r"\s+", " ", _code())
    assert "('amount_is', true, 'has the amount', 'does not have the amount')" in code
    assert "('count_is', true, 'has the count', 'does not have the count')" in code
    assert "ON CONFLICT (verb) DO NOTHING" in code


def test_claims_current_key_is_not_changed():
    # The event table exists so additive events never enter claims_current_key.
    assert "claims_current_key" not in _code()


def test_every_create_is_idempotent():
    code = _code()
    creates = re.findall(r"CREATE (?:UNIQUE )?(?:INDEX|TABLE)[^;(]*", code)
    assert creates
    assert all("IF NOT EXISTS" in c for c in creates), creates



def test_mention_column_is_closed():
    code = _code()
    assert ("mention TEXT NOT NULL DEFAULT 'event' CHECK (mention IN ('event', 'recap', 'running_total'))"
            in code)
