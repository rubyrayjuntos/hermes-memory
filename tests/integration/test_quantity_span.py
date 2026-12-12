"""quantity_span store behaviour (spec 2026-12-03 §5 database tests, ROADMAP item 5 exit).

Runs with --migrate against hermes_test (CI) or a local throwaway hermes_test.
"""
from __future__ import annotations

import json
import time
from decimal import Decimal

import pytest

from hermes_memory.extract_publish import publish_rules
from hermes_memory.extraction_jobs import job_specs
from hermes_memory.quantities import QUANTITY_EXTRACTOR, classify_aggregate, extract_quantities
from hermes_memory.store_quantities import write_quantities_on_conn
from hermes_memory.versions import QUANTITY_RULES_VERSION

from .claims_helpers import current, span

pytestmark = [pytest.mark.store, pytest.mark.integration]


async def _set_content(db_pool, span_id: int, content: str) -> None:
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE conversations SET content = $2 WHERE id = $1", span_id, content)


async def _span_with(store, db_pool, owner: str, minute: int, text: str, session: str = "s1") -> int:
    span_id = await span(store, owner, minute, session=session)
    await _set_content(db_pool, span_id, text)
    return span_id


async def _write(db_pool, span_id: int, text: str, version: str = QUANTITY_RULES_VERSION):
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            return await write_quantities_on_conn(conn, span_id, extract_quantities(text), version=version)


async def _live_rows(db_pool, owner: str):
    async with db_pool.acquire() as conn:
        return await conn.fetch(
            "SELECT * FROM quantity_span WHERE owner = $1 AND state = 'live' ORDER BY id", owner)


async def _embed(texts):
    return [[0.01] * 768 for _ in texts]


@pytest.mark.asyncio
async def test_quantity_span_and_indexes_exist_after_migrate(db_pool, clean_hermes_test_db):
    async with db_pool.acquire() as conn:
        idx = {r["indexname"] for r in await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'quantity_span'")}
        verbs = {r["verb"]: r["functional"] for r in await conn.fetch(
            "SELECT verb, functional FROM verb WHERE verb IN ('amount_is', 'count_is')")}
        cols = {r["column_name"] for r in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'claims' "
            "AND column_name IN ('amount', 'unit', 'currency')")}
    assert {"uq_quantity_span_event", "idx_quantity_span_item", "idx_quantity_span_event_date"} <= idx
    assert verbs == {"amount_is": True, "count_is": True}
    assert cols == {"amount", "unit", "currency"}


@pytest.mark.asyncio
async def test_two_distinct_15_dollar_events_do_not_collapse(store, db_pool, clean_hermes_test_db):
    """ROADMAP item 5 exit: two $15 events stay two rows and sum to 30.

    The same two literals as claims would share one claims_current_key row
    (owner, subject, verb, 'l:15', polarity). That collapse is asserted too,
    so the test shows the bug the table exists to prevent.
    """
    a = await _span_with(store, db_pool, "alice", 1, "I spent $15 on coffee.")
    b = await _span_with(store, db_pool, "alice", 2, "I spent $15 on coffee.", session="s2")
    await _write(db_pool, a, "I spent $15 on coffee.")
    await _write(db_pool, b, "I spent $15 on coffee.")
    rows = await _live_rows(db_pool, "alice")
    assert len(rows) == 2
    result = await store.aggregate_quantities("alice", classify_aggregate("How much did I spend on coffee in total?"))
    assert result.value == Decimal(30) and result.rows == 2
    assert set(result.span_ids) == {a, b}

    # The same two facts written as claims collapse to ONE current row.
    async with db_pool.acquire() as conn:
        await store.record_rule_claims(a, [{"subject": "coffee", "verb": "is", "object": "$15"}])
        await store.record_rule_claims(b, [{"subject": "coffee", "verb": "is", "object": "$15"}])
        n_current = await conn.fetchval(
            "SELECT count(*) FROM claims WHERE owner = 'alice' AND verb = 'is' AND object_canon = '15' "
            "AND status IN ('grounded', 'unconfirmed') AND valid_to IS NULL")
    assert n_current == 1


@pytest.mark.asyncio
async def test_retry_with_null_measures_inserts_nothing_nulls_not_distinct(store, db_pool, clean_hermes_test_db):
    text = "I rode Space Mountain three times."
    s = await _span_with(store, db_pool, "alice", 1, text)
    first = await _write(db_pool, s, text)
    second = await _write(db_pool, s, text)
    assert first == {"added": 1, "withdrawn": 0, "states": 0}
    assert second == {"added": 0, "withdrawn": 0, "states": 0}
    [row] = await _live_rows(db_pool, "alice")
    assert row["amount"] is None and row["currency"] is None and row["event_date"] is None
    async with db_pool.acquire() as conn:
        total = await conn.fetchval(
            "SELECT SUM(count_value) FROM quantity_span WHERE owner = 'alice' AND state = 'live'")
    assert total == Decimal(3)


@pytest.mark.asyncio
async def test_new_version_withdraws_the_older_rows_of_that_span(store, db_pool, clean_hermes_test_db):
    text = "I spent $15 on coffee."
    s = await _span_with(store, db_pool, "alice", 1, text)
    await _write(db_pool, s, text, version="0")
    diff = await _write(db_pool, s, text)
    assert diff == {"added": 1, "withdrawn": 1, "states": 0}
    rows = await _live_rows(db_pool, "alice")
    assert [r["extractor_version"] for r in rows] == [QUANTITY_RULES_VERSION]


@pytest.mark.asyncio
async def test_deleting_the_span_cascades_the_rows(store, db_pool, clean_hermes_test_db):
    text = "I spent $15 on coffee."
    s = await _span_with(store, db_pool, "alice", 1, text)
    await _write(db_pool, s, text)
    await store.delete_spans("alice", [s])
    async with db_pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM quantity_span WHERE span_id = $1", s) == 0


@pytest.mark.asyncio
async def test_owner_b_is_invisible_to_owner_a(store, db_pool, clean_hermes_test_db):
    text = "I rode Space Mountain three times."
    a = await _span_with(store, db_pool, "alice", 1, text, session="same")
    b = await _span_with(store, db_pool, "bob", 1, text, session="same")
    await _write(db_pool, a, text)
    await _write(db_pool, b, text)
    q = classify_aggregate("How many times did I ride Space Mountain?")
    ra = await store.aggregate_quantities("alice", q)
    assert ra.value == Decimal(3) and ra.span_ids == (a,)


@pytest.mark.asyncio
async def test_three_event_rows_sum_to_3_where_a_claim_key_would_be_1(store, db_pool, clean_hermes_test_db):
    text = "I rode Space Mountain once."
    ids = [await _span_with(store, db_pool, "alice", m, text, session=f"s{m}") for m in (1, 2, 3)]
    for s in ids:
        await _write(db_pool, s, text)
    r = await store.aggregate_quantities("alice", classify_aggregate("How many times did I ride Space Mountain?"))
    assert r.value == Decimal(3) and r.rows == 3


@pytest.mark.integration
@pytest.mark.asyncio
async def test_how_long_total_reports_in_the_largest_stored_unit(store, db_pool, clean_hermes_test_db):
    a = await _span_with(store, db_pool, "alice", 1, "It took me 2 weeks to finish the jigsaw puzzle.")
    b = await _span_with(store, db_pool, "alice", 2, "The second jigsaw puzzle took 3 days.", session="s2")
    await _write(db_pool, a, "It took me 2 weeks to finish the jigsaw puzzle.")
    await _write(db_pool, b, "The second jigsaw puzzle took 3 days.")
    r = await store.aggregate_quantities(
        "alice", classify_aggregate("How long did the jigsaw puzzles take me in total?"))
    assert r.unit == "week" and r.rows == 2
    assert abs(r.value - Decimal(17) / Decimal(7)) < Decimal("0.0001")


@pytest.mark.asyncio
async def test_duration_sum_converts_to_the_question_unit(store, db_pool, clean_hermes_test_db):
    a = await _span_with(store, db_pool, "alice", 1, "I spent 2 hours playing Celeste.")
    b = await _span_with(store, db_pool, "alice", 2, "I spent 30 minutes playing Celeste.", session="s2")
    await _write(db_pool, a, "I spent 2 hours playing Celeste.")
    await _write(db_pool, b, "I spent 30 minutes playing Celeste.")
    r = await store.aggregate_quantities("alice", classify_aggregate("How many hours did I spend playing Celeste?"))
    assert r.value == Decimal("2.5") and r.unit == "hour"


@pytest.mark.asyncio
async def test_date_diff_between_two_dated_events(store, db_pool, clean_hermes_test_db):
    a = await _span_with(store, db_pool, "alice", 1, "On March 1, 2026 I paid $40 for the dentist visit.")
    b = await _span_with(store, db_pool, "alice", 2, "On March 11, 2026 I paid $90 for the eye exam.", session="s2")
    await _write(db_pool, a, "On March 1, 2026 I paid $40 for the dentist visit.")
    await _write(db_pool, b, "On March 11, 2026 I paid $90 for the eye exam.")
    r = await store.aggregate_quantities(
        "alice", classify_aggregate("How many days passed between my dentist visit and my eye exam?"))
    assert r.value == Decimal(10) and r.unit == "day"


@pytest.mark.asyncio
async def test_aggregate_miss_is_empty_not_zero(store, db_pool, clean_hermes_test_db):
    r = await store.aggregate_quantities("alice", classify_aggregate("How much did I spend on coffee in total?"))
    assert r.value is None and r.rows == 0


@pytest.mark.asyncio
async def test_budget_timeline_and_salary_stay_independent(store, db_pool, clean_hermes_test_db):
    s1 = await _span_with(store, db_pool, "alice", 1, "My budget is $400.")
    s2 = await _span_with(store, db_pool, "alice", 2, "My salary is $5000.")
    s3 = await _span_with(store, db_pool, "alice", 3, "My budget is $500.")
    for s, text in ((s1, "My budget is $400."), (s2, "My salary is $5000."), (s3, "My budget is $500.")):
        assert (await _write(db_pool, s, text))["states"] == 1
    assert await current(db_pool, "alice", "budget", "amount_is") == [("$500", "positive")]
    assert await current(db_pool, "alice", "salary", "amount_is") == [("$5000", "positive")]
    async with db_pool.acquire() as conn:
        closed = await conn.fetchval(
            "SELECT count(*) FROM claims c JOIN entity e ON e.owner = c.owner AND e.id = c.subject_id "
            "WHERE c.owner = 'alice' AND e.name_norm = 'budget' AND c.valid_to IS NOT NULL "
            "AND c.status = 'grounded'")
        typed = await conn.fetchrow(
            "SELECT c.amount, c.unit, c.currency FROM claims c JOIN entity e "
            "ON e.owner = c.owner AND e.id = c.subject_id WHERE c.owner = 'alice' AND e.name_norm = 'budget' "
            "AND c.valid_to IS NULL AND c.status = 'grounded'")
    assert closed == 1
    assert (typed["amount"], typed["unit"], typed["currency"]) == (Decimal(500), "usd", "USD")
    r = await store.aggregate_quantities("alice", classify_aggregate("What is my budget now?"))
    assert r.value == Decimal(500) and r.route == "latest"


@pytest.mark.asyncio
async def test_count_is_stocks_stay_independent_and_lives_in_is_one_key(store, db_pool, clean_hermes_test_db):
    s1 = await _span_with(store, db_pool, "alice", 1, "I have 3 bikes.")
    s2 = await _span_with(store, db_pool, "alice", 2, "I have 2 cars.")
    await _write(db_pool, s1, "I have 3 bikes.")
    await _write(db_pool, s2, "I have 2 cars.")
    assert await current(db_pool, "alice", "bikes", "count_is") == [("3", "positive")]
    assert await current(db_pool, "alice", "cars", "count_is") == [("2", "positive")]
    n1 = await span(store, "alice", 3)
    n2 = await span(store, "alice", 4)
    await store.record_rule_claims(n1, [{"subject": "I", "verb": "lives_in", "object": "NYC"}])
    await store.record_rule_claims(n2, [{"subject": "I", "verb": "lives_in", "object": "Austin"}])
    assert await current(db_pool, "alice", "", "lives_in") == [("Austin", "positive")]


@pytest.mark.asyncio
async def test_rules_publish_writes_quantities_only_when_enabled(store, db_pool, clean_hermes_test_db):
    text = "I rode Space Mountain three times."
    for owner, enabled in (("off", False), ("on", True)):
        span_id = await _span_with(store, db_pool, owner, 1, text)
        kind, op_id, payload = job_specs(span_id)[0]
        await store.job_add(owner, kind, op_id, payload)
        [(job_id, fence, _)] = await store.job_claim(kind, "w1", 1, lease_s=60)
        async with db_pool.acquire() as conn:
            await publish_rules(conn, _embed, job_id, fence, quantities=enabled)
    assert await _live_rows(db_pool, "off") == []
    [row] = await _live_rows(db_pool, "on")
    assert (row["extractor"], row["extractor_version"]) == (QUANTITY_EXTRACTOR, QUANTITY_RULES_VERSION)
    assert row["count_value"] == Decimal(3)


@pytest.mark.asyncio
async def test_pasted_log_and_code_fence_write_no_rows(store, db_pool, clean_hermes_test_db):
    text = "Here is the log:\n```\nWorker uses 4GB and spent $15 in 3 hours\n```\n"
    span_id = await _span_with(store, db_pool, "alice", 1, text)
    kind, op_id, payload = job_specs(span_id)[0]
    await store.job_add("alice", kind, op_id, payload)
    [(job_id, fence, _)] = await store.job_claim(kind, "w1", 1, lease_s=60)
    async with db_pool.acquire() as conn:
        await publish_rules(conn, _embed, job_id, fence, quantities=True)
    assert await _live_rows(db_pool, "alice") == []


@pytest.mark.asyncio
async def test_assistant_turns_write_no_rows(store, db_pool, clean_hermes_test_db):
    tid = int(await store.insert_turn("s1", "alice", "assistant", "You spent $15 on coffee.", None,
                                      ts="2026-01-01T00:01:00+00:00"))
    added = await _write(db_pool, tid, "You spent $15 on coffee.")
    assert added == {"added": 0, "withdrawn": 0, "states": 0}


@pytest.mark.asyncio
async def test_summary_hash_only_no_raw_turn_text(store, db_pool, clean_hermes_test_db):
    text = "I spent $15 on coffee." + " and then a lot of unrelated words" * 20
    s = await _span_with(store, db_pool, "alice", 1, text)
    await _write(db_pool, s, text)
    [row] = await _live_rows(db_pool, "alice")
    assert len(row["summary"]) <= 160 and len(row["slice_hash"]) == 64
    assert text not in json.dumps({k: str(v) for k, v in dict(row).items()})


@pytest.mark.asyncio
async def test_aggregate_p95_over_a_seeded_10k_turn_owner(store, db_pool, clean_hermes_test_db):
    """Spec §3.4 gate: aggregate statement p95 <= 40 ms at 10k turns. Reported, then asserted."""
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO conversations (session_id, agent_identity, role, content, ts) "
                "SELECT 's' || (g % 200), 'perf', 'user', 'turn ' || g, now() FROM generate_series(1, 10000) g")
            await conn.execute(
                "INSERT INTO quantity_span (owner, span_id, session_id, slice_start, item_canon, count_value, "
                "amount, unit, currency, summary, slice_hash, extractor, extractor_version, event_time) "
                "SELECT 'perf', c.id, c.session_id, 0, "
                "(ARRAY['coffee','space mountain','parking','games','bike lights'])[1 + c.id % 5], "
                "CASE WHEN c.id % 3 = 0 THEN 1 END, CASE WHEN c.id % 3 <> 0 THEN 15 END, "
                "CASE WHEN c.id % 3 = 0 THEN 'count' ELSE 'usd' END, CASE WHEN c.id % 3 <> 0 THEN 'USD' END, "
                "'seeded', repeat('a', 64), $1, $2, c.ts FROM conversations c WHERE c.agent_identity = 'perf'",
                QUANTITY_EXTRACTOR, QUANTITY_RULES_VERSION)
            await conn.execute("ANALYZE quantity_span")
    q = classify_aggregate("How much did I spend on coffee in total?")
    timings = []
    for _ in range(40):
        t0 = time.perf_counter()
        r = await store.aggregate_quantities("perf", q)
        timings.append((time.perf_counter() - t0) * 1000)
    timings.sort()
    p95 = timings[int(0.95 * (len(timings) - 1))]
    print(f"quantity aggregate p95_ms={p95:.2f} rows={r.rows}")
    assert r.rows > 0
    assert p95 <= 40.0



# --- Sprint 4 follow-up: restatements, running totals, turn-dated date_diff -----------------------

@pytest.mark.asyncio
async def test_restated_event_across_sessions_counts_once(store, db_pool, clean_hermes_test_db):
    first = "I got new bike lights installed, which were $40."
    again = "I recently got new bike lights installed, which were $40."
    a = await _span_with(store, db_pool, "alice", 1, first)
    b = await _span_with(store, db_pool, "alice", 2, again, session="s2")
    c = await _span_with(store, db_pool, "alice", 3, "I bought a bike helmet for $120.", session="s3")
    await _write(db_pool, a, first)
    await _write(db_pool, b, again)
    await _write(db_pool, c, "I bought a bike helmet for $120.")
    assert len(await _live_rows(db_pool, "alice")) == 3  # rows stay; the aggregate collapses
    r = await store.aggregate_quantities("alice", classify_aggregate("How much did I spend on my bike in total?"))
    assert r.value == Decimal(160) and r.rows == 2


@pytest.mark.asyncio
async def test_running_total_counts_take_the_latest(store, db_pool, clean_hermes_test_db):
    early = "I've made a Negroni at home 5 times now."
    later = "I've made a Negroni at home 10 times now."
    a = await _span_with(store, db_pool, "alice", 1, early)
    b = await _span_with(store, db_pool, "alice", 5, later, session="s2")
    await _write(db_pool, a, early)
    await _write(db_pool, b, later)
    r = await store.aggregate_quantities("alice", classify_aggregate("How many times have I made a Negroni at home?"))
    assert r.value == Decimal(10) and r.rows == 1 and r.span_ids == (b,)


def _vec(i: int) -> str:
    v = [0.0] * 768
    v[i] = 1.0
    return "[" + ",".join(str(x) for x in v) + "]"


@pytest.mark.asyncio
async def test_date_diff_reads_turn_dates_when_the_turns_carry_no_number(store, db_pool, clean_hermes_test_db):
    rows = [("s1", "2026-03-04T12:00:00+00:00", "I went to the gardening workshop at the library today.", 0),
            ("s2", "2026-03-10T09:00:00+00:00", "I planted the tomato seedlings in the back yard today.", 1),
            ("s3", "2026-03-12T09:00:00+00:00", "Unrelated chat about a movie I liked.", 2)]
    ids = []
    for session, ts, text, dim in rows:
        sid = int(await store.insert_turn(session, "alice", "user", text, None, ts=ts))
        async with db_pool.acquire() as conn:
            await conn.execute("UPDATE conversations SET embedding = $2::vector WHERE id = $1", sid, _vec(dim))
        ids.append(sid)
    q = classify_aggregate(
        "How many days passed between the day I attended the gardening workshop and the day I planted the tomato seedlings?")
    r = await store.date_diff_from_turns("alice", q, [_vec(0), _vec(1)])
    assert r.route == "date_diff" and r.value == Decimal(6) and r.unit == "day"
    assert r.span_ids == (ids[0], ids[1])
    # Owner-scoped: another owner sees nothing.
    other = await store.date_diff_from_turns("bob", q, [_vec(0), _vec(1)])
    assert other.value is None and other.rows == 0



# --- Sprint 4b: named-item coverage and context-only matches (paraphrased turns) ------------------

@pytest.mark.asyncio
async def test_a_two_item_total_abstains_when_one_item_has_no_rows(store, db_pool, clean_hermes_test_db):
    text = "I bought a rain jacket for $120."
    a = await _span_with(store, db_pool, "alice", 1, text)
    await _write(db_pool, a, text)
    q = classify_aggregate("What is the total amount I spent on the rain jacket and the hiking poles?")
    r = await store.aggregate_quantities("alice", q)
    assert r.value is None and r.rows == 0
    other = "The hiking poles were $60."
    b = await _span_with(store, db_pool, "alice", 2, other, session="s2")
    await _write(db_pool, b, other)
    r = await store.aggregate_quantities("alice", q)
    assert r.value == Decimal(180) and r.rows == 2


@pytest.mark.asyncio
async def test_a_row_naming_only_the_context_is_not_summed(store, db_pool, clean_hermes_test_db):
    texts = ["I got a dog leash for $25.", "I got a chew toy for Rex for $8.",
             "I also got a new dog bed for Rex, it was $70."]
    for m, text in enumerate(texts, start=1):
        s = await _span_with(store, db_pool, "alice", m, text, session=f"s{m}")
        await _write(db_pool, s, text)
    r = await store.aggregate_quantities(
        "alice", classify_aggregate("What is the total cost of the dog leash and the chew toy I got for Rex?"))
    assert r.value == Decimal(33) and r.rows == 2

