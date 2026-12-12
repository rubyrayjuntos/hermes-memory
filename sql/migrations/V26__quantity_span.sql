-- V26__quantity_span.sql — typed quantity rows (ROADMAP item 5, Sprint 4)
--
-- Spec: docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md §3.2, §4.
--
-- 1. quantity_span: one row per additive event mention ("$15 on coffee",
--    "rode Space Mountain three times", "30 hours"). Never inserted into
--    claims_current_key, so two distinct $15 events stay two rows and SUM
--    stays right. A span projection: deleted with its span (FK cascade).
--    No raw turn text: summary is the redacted matched slice (<= 160 chars)
--    and slice_hash is the SHA-256 of that redacted slice.
-- 2. uq_quantity_span_event is NULLS NOT DISTINCT (PostgreSQL >= 15; the
--    image pins apache/age:release_PG17_1.6.0) so a retried rules publish of a
--    bare count (amount, currency, event_date all NULL) inserts nothing.
--    slice_start keeps two identical mentions in one turn distinct while a
--    retry (same offsets) stays idempotent.
--    mention is the rules' aspect of the mention: 'running_total' ("six times now") replaces
--    earlier rows of its unit at aggregate time; 'recap' ("recently", "like I said") collapses
--    into a matching event. Rows are never deleted for this; the aggregate decides.
-- 3. claims gets nullable typed measure columns (amount, unit, currency): a
--    typed copy of the literal for state quantities, never part of a key.
-- 4. Two functional verbs for state quantities. The subject is the attribute
--    entity (budget, salary, bikes), so budget and salary are two timelines.
--
-- Idempotent: IF NOT EXISTS everywhere, ON CONFLICT DO NOTHING for verbs.
-- No existing claim rows are rewritten (no amount_is/count_is rows exist
-- before this migration, so the spec's optional literal parse has no input).
-- Production (hermes_memory_installed) gets this only through the operator's
-- own backup + counts + confirm upgrade flow.

CREATE TABLE IF NOT EXISTS quantity_span (
    owner TEXT NOT NULL,
    id BIGSERIAL NOT NULL,
    span_id BIGINT NOT NULL,
    session_id TEXT NOT NULL,
    slice_start INTEGER NOT NULL CHECK (slice_start >= 0),
    kind TEXT NOT NULL DEFAULT 'event' CHECK (kind = 'event'),
    item_canon TEXT NOT NULL CHECK (item_canon <> ''),
    count_value NUMERIC,
    amount NUMERIC,
    unit TEXT CHECK (unit IN ('count', 'usd', 'hour', 'minute', 'day', 'week')),
    currency TEXT,
    event_date DATE,
    summary TEXT NOT NULL CHECK (char_length(summary) <= 160),
    slice_hash TEXT NOT NULL CHECK (slice_hash ~ '^[0-9a-f]{64}$'),
    extractor TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    event_time TIMESTAMPTZ NOT NULL,
    mention TEXT NOT NULL DEFAULT 'event' CHECK (mention IN ('event', 'recap', 'running_total')),
    state TEXT NOT NULL DEFAULT 'live' CHECK (state IN ('live', 'withdrawn')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (owner, id),
    FOREIGN KEY (owner, span_id) REFERENCES conversations (agent_identity, id) ON DELETE CASCADE,
    CHECK (count_value IS NOT NULL OR amount IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_quantity_span_event ON quantity_span (
    owner, span_id, slice_start, extractor, extractor_version, item_canon,
    count_value, amount, unit, currency, event_date)
    NULLS NOT DISTINCT
    WHERE state = 'live';

CREATE INDEX IF NOT EXISTS idx_quantity_span_item
    ON quantity_span (owner, item_canon, state) WHERE state = 'live';
CREATE INDEX IF NOT EXISTS idx_quantity_span_event_date
    ON quantity_span (owner, event_date) WHERE state = 'live';
CREATE INDEX IF NOT EXISTS idx_quantity_span_span
    ON quantity_span (owner, span_id);

ALTER TABLE claims ADD COLUMN IF NOT EXISTS amount NUMERIC;
ALTER TABLE claims ADD COLUMN IF NOT EXISTS unit TEXT;
ALTER TABLE claims ADD COLUMN IF NOT EXISTS currency TEXT;

INSERT INTO verb (verb, functional, phrase, neg_phrase) VALUES
    ('amount_is', true, 'has the amount', 'does not have the amount'),
    ('count_is', true, 'has the count', 'does not have the count')
ON CONFLICT (verb) DO NOTHING;
