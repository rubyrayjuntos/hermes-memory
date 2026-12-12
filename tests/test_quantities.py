"""Typed quantity rules and the aggregate router (spec 2026-12-03 §3.3, §3.4, §5 pure tests).

Pure: no database. The store and prefetch tests are in
tests/integration/test_quantity_span.py and tests/test_quantity_prefetch.py.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from hermes_memory.quantities import (
    QUANTITY_EXTRACTOR,
    AggregateResult,
    classify_aggregate,
    collapse_restatements,
    event_date_from_turn,
    extract_quantities,
    format_aggregate_line,
    parse_state_measure,
)
from hermes_memory.versions import QUANTITY_RULES_VERSION

ANCHOR = datetime(2026, 3, 14, 15, 0, tzinfo=timezone.utc)


def _events(text, anchor=None):
    return [q for q in extract_quantities(text, anchor=anchor) if q["kind"] == "event"]


def _states(text, anchor=None):
    return [q for q in extract_quantities(text, anchor=anchor) if q["kind"] == "state"]


def test_extractor_identity_is_pinned():
    assert QUANTITY_EXTRACTOR == "rules_quantity"
    assert QUANTITY_RULES_VERSION == "2"


def test_three_times_is_one_event_with_count_value_3():
    [ev] = _events("I rode Space Mountain three times.")
    assert ev["count_value"] == Decimal(3)
    assert ev["item_canon"] == "rode space mountain"
    assert ev["amount"] is None and ev["unit"] == "count" and ev["currency"] is None


@pytest.mark.parametrize("word,n", [("once", 1), ("twice", 2), ("thrice", 3)])
def test_once_twice_thrice_store_count_values(word, n):
    [ev] = _events(f"I rode Space Mountain {word} at the park.")
    assert ev["count_value"] == Decimal(n)
    assert "space mountain" in ev["item_canon"]


def test_digit_times_and_x_count():
    [a] = _events("We went bowling 4 times.")
    assert a["count_value"] == Decimal(4)
    [b] = _events("I watched Dune 2x.")
    assert b["count_value"] == Decimal(2)


def test_rate_is_not_an_event_count():
    assert _events("I practice yoga three times a week.") == []
    assert _events("I go swimming twice per month.") == []


def test_once_as_a_conjunction_is_not_a_count():
    assert _events("Once I got home, I made dinner.") == []
    assert _events("I fixed everything at once.") == []


def test_bare_dollar_means_usd():
    [ev] = _events("I spent $15 on coffee.")
    assert ev["amount"] == Decimal(15)
    assert ev["currency"] == "USD" and ev["unit"] == "usd"
    assert ev["item_canon"] == "coffee"
    assert ev["count_value"] is None


def test_usd_suffix_and_thousands_and_cents():
    [a] = _events("The repair was 1,250 USD for the roof.")
    assert a["amount"] == Decimal(1250) and a["currency"] == "USD"
    [b] = _events("I paid $3.50 for parking.")
    assert b["amount"] == Decimal("3.50")


def test_two_15_dollar_sentences_with_different_items_are_two_rows():
    rows = _events("I spent $15 on coffee. Later I spent $15 on parking.")
    assert len(rows) == 2
    assert {r["item_canon"] for r in rows} == {"coffee", "parking"}
    assert all(r["amount"] == Decimal(15) for r in rows)


def test_which_were_clause_borrows_the_item_from_the_previous_clause():
    [ev] = _events("I got a new set of bike lights installed, which were $40.")
    assert ev["amount"] == Decimal(40)
    assert "bike" in ev["item_canon"].split() and "lights" in ev["item_canon"].split()


def test_explicit_minus_keeps_the_sign():
    [ev] = _events("My refund came to -$20 for the cancelled class.")
    assert ev["amount"] == Decimal(-20)


def test_durations():
    [h] = _events("It took me 30 hours to finish The Last of Us Part II.")
    assert (h["amount"], h["unit"]) == (Decimal(30), "hour")
    assert "part" in h["item_canon"].split()
    [m] = _events("I jogged for 45 minutes this morning.")
    assert (m["amount"], m["unit"]) == (Decimal(45), "minute")
    [d] = _events("I spent 3 days camping at Yosemite.")
    assert (d["amount"], d["unit"]) == (Decimal(3), "day")
    [w] = _events("The kitchen remodel took two weeks.")
    assert (w["amount"], w["unit"]) == (Decimal(2), "week")


def test_relative_ago_is_not_a_duration():
    assert all(q["unit"] != "day" for q in _events("I moved here 3 days ago."))


def test_soft_quantities_abstain():
    assert _events("I rode it a couple of times.") == []
    assert _events("I spent about seventy hours on it.") == []
    assert _events("The expensive one was nice.") == []


def test_questions_hypotheticals_and_plans_abstain():
    assert _events("Should I spend $15 on coffee?") == []
    assert _events("If I spent $15 on coffee every day, what then") == []
    assert _events("I plan to spend $500 on a new bike.") == []
    assert _events("I will spend 3 days in Austin.") == []


def test_negated_spend_abstains():
    assert _events("I didn't spend $15 on coffee.") == []


def test_empty_item_abstains():
    assert _events("$15.") == []
    assert _events("It was 3 hours.") == []


def test_iso_and_month_dates_fill_event_date():
    [a] = _events("On 2026-02-03 I spent $12 on lunch.", anchor=ANCHOR)
    assert a["event_date"] == date(2026, 2, 3)
    [b] = _events("I raised $250 for the food bank on March 12, 2026.")
    assert b["event_date"] == date(2026, 3, 12)
    [c] = _events("I raised $250 for the food bank on March 12th.", anchor=ANCHOR)
    assert c["event_date"] == date(2026, 3, 12)


def test_relative_dates_need_the_anchor():
    [a] = _events("Yesterday I spent $9 on a sandwich.", anchor=ANCHOR)
    assert a["event_date"] == date(2026, 3, 13)
    [b] = _events("Yesterday I spent $9 on a sandwich.")
    assert b["event_date"] is None and b["amount"] == Decimal(9)
    [c] = _events("I spent $9 on a sandwich 2 days ago.", anchor=ANCHOR)
    assert c["event_date"] == date(2026, 3, 12)


def test_month_without_year_and_without_anchor_stays_null():
    [a] = _events("I raised $250 for the food bank on March 12th.")
    assert a["event_date"] is None


def test_state_amount_attaches_to_the_attribute_not_self():
    [st] = _states("My budget is $400.")
    assert st["subject"] == "budget" and st["verb"] == "amount_is" and st["object"] == "$400"
    assert st["amount"] == Decimal(400) and st["currency"] == "USD"
    assert _events("My budget is $400.") == []


def test_state_count_is_for_a_stock():
    [st] = _states("I have 3 bikes.")
    assert (st["subject"], st["verb"], st["object"]) == ("bikes", "count_is", "3")
    assert st["amount"] == Decimal(3) and st["unit"] == "count"
    [two] = _states("I currently own two cars.")
    assert (two["subject"], two["object"]) == ("cars", "2")


def test_state_in_a_question_abstains():
    assert _states("Is my budget $400?") == []
    assert _states("Do I have 3 bikes?") == []


def test_parse_state_measure_from_surface():
    assert parse_state_measure("amount_is", "$500") == (Decimal(500), "usd", "USD")
    assert parse_state_measure("count_is", "3") == (Decimal(3), "count", None)
    assert parse_state_measure("lives_in", "Austin") == (None, None, None)
    assert parse_state_measure("amount_is", "a lot") == (None, None, None)


def test_summary_is_bounded_redacted_and_hashed_after_redaction():
    text = "I paid $15 for the API with password hunter2secret9 today."
    [ev] = _events(text)
    assert len(ev["summary"]) <= 160
    assert "hunter2secret9" not in ev["summary"]
    assert ev["slice_hash"] == hashlib.sha256(ev["summary"].encode()).hexdigest()


def test_summary_is_the_matched_slice_not_the_whole_turn():
    long_tail = " filler" * 80
    [ev] = _events("I spent $15 on coffee." + long_tail)
    assert len(ev["summary"]) <= 160
    assert "coffee" in ev["summary"]


def test_slice_start_distinguishes_two_mentions_in_one_turn():
    rows = _events("I spent $15 on coffee. I spent $15 on coffee.")
    assert len(rows) == 2
    assert rows[0]["slice_start"] != rows[1]["slice_start"]


def test_extractor_is_deterministic():
    text = "I rode Space Mountain three times and spent $15 on coffee."
    assert extract_quantities(text) == extract_quantities(text)


# --- router (§3.4) ---------------------------------------------------------

@pytest.mark.parametrize("question,route", [
    ("How many times did I ride Space Mountain?", "count"),
    ("How often did I go bowling?", "lookup"),
    ("How much total money have I spent on bike-related expenses?", "sum"),
    ("How many hours have I spent playing games in total?", "sum"),
    ("How many days did I spend on camping trips this year?", "sum"),
    ("How many days passed between my dentist visit and my eye exam?", "date_diff"),
    ("How many days did it take for my backpack to arrive after I bought it?", "lookup"),
    ("What is my budget now?", "latest"),
    ("How many bikes do I currently have?", "latest"),
    ("What did I name my cat?", "lookup"),
    ("Where did I go on vacation?", "lookup"),
])
def test_router_routes(question, route):
    assert classify_aggregate(question).route == route


def test_router_item_and_unit_hints():
    q = classify_aggregate("How many times did I ride Space Mountain?")
    assert {"space", "mountain"} <= set(q.item_tokens)
    assert "times" not in q.item_tokens and "many" not in q.item_tokens
    assert q.unit_class == "count"
    money = classify_aggregate("How much money did I spend on coffee in total?")
    assert money.unit_class == "money" and "coffee" in money.item_tokens
    hours = classify_aggregate("How many hours did I spend playing games?")
    assert hours.unit_class == "duration" and hours.target_unit == "hour"


def test_router_item_tokens_include_singular_and_plural():
    q = classify_aggregate("How many hours have I spent playing games in total?")
    assert "game" in q.item_tokens and "games" in q.item_tokens


def test_date_diff_splits_two_items():
    q = classify_aggregate("How many days passed between my dentist visit and my eye exam?")
    assert len(q.items) == 2
    assert "dentist" in q.items[0] and "eye" in q.items[1]


# Precision tuning from the Sprint 4 ablation (spec 3.4 "tune only by the ablation"). The questions
# below are paraphrases written for this test, not benchmark text.
@pytest.mark.parametrize("question", [
    "How much more did the repair cost than the first estimate?",
    "How much will I save if I take the bus instead of a cab?",
    "How much did I pay for each candle I bought for my team?",
    "How many weeks ago did I go to the pottery class?",
    "How many hours do I usually work in a typical week?",
    "How much did I make at the craft fair on my most recent visit?",
    "How many paintings have I finished since I started again two weeks ago?",
    "How many plants do I own?",
    "How many chapters of the course have I completed so far?",
    "How long had I been running when I signed up for the race?",
    "What is the difference between the rent and the deposit?",
    "How much discount do I get at the bakery?",
    "How many days a week do I go swimming?",
    "How many years in total did I spend at university and grad school?",
    "What is the total number of months I lived in Denver and Boise?",
    "How many months passed between my move and my first promotion?",
    "How many weeks had I been knitting when I joined the guild?",
])
def test_router_sends_comparisons_rates_and_distinct_counts_to_lookup(question):
    assert classify_aggregate(question).route == "lookup"


def test_router_count_route_is_event_times_only():
    assert classify_aggregate("How many times did I go to the climbing gym?").route == "count"
    assert classify_aggregate("How many climbing gym sessions did I go to?").route == "lookup"


def test_router_how_long_needs_a_total_cue_and_leaves_the_unit_to_the_rows():
    q = classify_aggregate("How long did I spend on the two puzzles combined?")
    assert q.route == "sum" and q.unit_class == "duration" and q.target_unit is None
    assert classify_aggregate("How long did I spend on the puzzle?").route == "lookup"


def test_router_date_diff_needs_two_named_events():
    assert classify_aggregate("How many days passed since I bought the lamp?").route == "lookup"


def test_unit_price_with_each_abstains_without_a_quantity():
    assert _events("The tickets were $20 apiece.") == []
    assert _events("The hotel was $90 a night.") == []


def test_lookup_has_no_items():
    q = classify_aggregate("What did I name my cat?")
    assert q.route == "lookup" and q.item_tokens == ()


# --- renderer --------------------------------------------------------------

def test_aggregate_line_shape():
    line = format_aggregate_line(AggregateResult(
        route="count", item="space mountain", value=Decimal(3), unit="count",
        rows=1, span_ids=(101, 102)))
    assert line == '<aggregate op="count" item="space mountain" value="3" unit="count" rows="1" spans="101,102"/>'


def test_aggregate_line_empty_reports_no_stored_quantity_and_never_zero():
    line = format_aggregate_line(AggregateResult(
        route="sum", item="coffee", value=None, unit="usd", rows=0, span_ids=()))
    assert 'value="none"' in line and 'rows="0"' in line
    assert 'value="0"' not in line
    assert "no stored quantity" in line


def test_aggregate_line_escapes_and_trims_decimals():
    line = format_aggregate_line(AggregateResult(
        route="sum", item='a "quoted" <item>', value=Decimal("12.50"), unit="usd",
        rows=2, span_ids=(1, 2)))
    assert "&quot;quoted&quot;" in line and "&lt;item&gt;" in line
    assert 'value="12.5"' in line


def test_aggregate_line_caps_span_list():
    line = format_aggregate_line(AggregateResult(
        route="count", item="x", value=Decimal(40), unit="count", rows=40,
        span_ids=tuple(range(1, 41))))
    spans = line.split('spans="')[1].split('"')[0].split(",")
    assert len(spans) == 20



# --- Sprint 4 follow-up: restatements, running totals, wider rules, turn dates ------------------
# All sentences below are written for these tests, not benchmark text.

def test_plain_statement_is_an_event_and_a_recap_cue_marks_a_restatement():
    [plain] = _events("I got new bike lights installed, which were $40.")
    [recap] = _events("I recently got new bike lights installed, which were $40.")
    assert plain["mention"] == "event"
    assert recap["mention"] == "recap"
    [told] = _events("Like I said, the bike lights were $40.")
    assert told["mention"] == "recap"


@pytest.mark.parametrize("text", [
    "I've worn my new boots four times already.",
    "That's six times now that I've worn the boots.",
    "I've practiced the song 10 times so far.",
    "We've met up twice already.",
    "I've already put in 12 hours on the sculpture.",
])
def test_running_total_cues(text):
    [row] = _events(text)
    assert row["mention"] == "running_total"


def test_simple_past_counts_stay_events():
    [row] = _events("I rode Space Mountain three times at Disneyland.")
    assert row["mention"] == "event"


def test_approximate_numerals_are_stored_as_stated_but_bounds_still_abstain():
    [row] = _events("I spent around 70 hours playing Odyssey.")
    assert (row["amount"], row["unit"]) == (Decimal(70), "hour")
    [gift] = _events("I got my sister a necklace that cost about $200.")
    assert gift["amount"] == Decimal(200)
    assert _events("I helped raise over $1,000 at the bake sale.") == []
    assert _events("I spent at least 5 hours on it.") == []
    assert _events("I spent about seventy hours on it.") == []


def test_a_question_keeps_a_number_in_a_first_person_past_clause():
    [row] = _events("Can you suggest games like Celeste, which took me 10 hours to complete?")
    assert (row["amount"], row["unit"]) == (Decimal(10), "hour")
    assert _events("Can I spend $50 on a new lamp?") == []
    assert _events("Is 3 hours enough for the museum?") == []


@pytest.mark.parametrize("text,amount,unit", [
    ("I watched all the main films in a week and a half.", Decimal("1.5"), "week"),
    ("The audiobook took me two and a half weeks to finish.", Decimal("2.5"), "week"),
    ("I jogged for half an hour on Saturday.", Decimal(30), "minute"),
    ("The drive took me an hour and a half.", Decimal("1.5"), "hour"),
])
def test_half_durations(text, amount, unit):
    [row] = _events(text)
    assert (row["amount"], row["unit"]) == (amount, unit)


def test_unit_price_times_a_stated_quantity_is_one_total():
    [row] = _events("I sold 20 potted herbs at the spring market for $7.5 each.")
    assert row["amount"] == Decimal("150.0")
    [mugs] = _events("I bought 6 mugs at $12 each.")
    assert mugs["amount"] == Decimal(72)


def test_item_borrows_an_earlier_clause_when_the_number_clause_is_empty():
    [row] = _events("The mechanic said I had to replace the chain, which I did, and it cost me $25.")
    assert "chain" in row["item_canon"].split()


def test_item_borrows_the_previous_sentence_for_a_pronoun_clause():
    rows = _events("Could I claim the waterproof car cover on my insurance? I remember it cost me $120.")
    [row] = rows
    assert {"car", "cover"} <= set(row["item_canon"].split())


def _row(value, *, unit="usd", item="bike lights", mention="event", event_date=None, t=1, span=None):
    return {"amount": Decimal(value) if unit != "count" else None,
            "count_value": Decimal(value) if unit == "count" else None,
            "unit": unit, "item_canon": item, "mention": mention, "event_date": event_date,
            "event_time": datetime(2026, 3, t, tzinfo=timezone.utc), "span_id": span or t}


def test_two_plain_identical_events_both_count():
    kept = collapse_restatements([_row(15, item="coffee", t=1), _row(15, item="coffee", t=2)])
    assert len(kept) == 2


def test_a_recap_of_the_same_item_and_amount_collapses_into_the_event():
    rows = [_row(40, t=1), _row(40, mention="recap", t=2), _row(40, mention="recap", t=3)]
    assert len(collapse_restatements(rows)) == 1


def test_same_explicit_date_same_amount_same_item_is_one_event():
    d = date(2026, 2, 3)
    rows = [_row(15, item="car wash", event_date=d, t=4), _row(15, item="car wash", event_date=d, t=9)]
    assert len(collapse_restatements(rows)) == 1


def test_a_recap_with_a_different_amount_or_item_stays():
    rows = [_row(40, t=1), _row(25, mention="recap", t=2), _row(40, item="helmet", mention="recap", t=3)]
    assert len(collapse_restatements(rows)) == 3


def test_running_totals_keep_the_latest_and_later_events_only():
    rows = [_row(5, unit="count", item="negroni home", mention="running_total", t=1),
            _row(2, unit="count", item="negroni home", t=2),
            _row(10, unit="count", item="negroni home", mention="running_total", t=5),
            _row(1, unit="count", item="negroni home", t=7)]
    kept = collapse_restatements(rows)
    assert sorted(int(r["count_value"]) for r in kept) == [1, 10]


def test_date_diff_query_keeps_the_two_event_phrases():
    q = classify_aggregate("How many days passed between the day I repotted the fern and the day I gave cuttings to my neighbor?")
    assert q.route == "date_diff" and len(q.item_phrases) == 2
    assert "repotted the fern" in q.item_phrases[0]


@pytest.mark.parametrize("text,expected", [
    ("I just harvested my first herbs from the garden kit today.", date(2026, 3, 14)),
    ("I attended the spring festival at the temple on February 26th.", date(2026, 2, 26)),
    ("I fixed my mountain bike yesterday.", date(2026, 3, 13)),
    ("I planted the tomato seedlings 3 days ago.", date(2026, 3, 11)),
    ("I went to the gardening workshop last Tuesday.", date(2026, 3, 10)),
    ("I have been thinking about the gardening workshop.", date(2026, 3, 14)),
])
def test_event_date_from_turn(text, expected):
    assert event_date_from_turn(text, ("gardening", "workshop", "herbs", "festival", "bike", "tomato"),
                                anchor=ANCHOR) == expected


@pytest.mark.parametrize("text,subject,value", [
    ("I've got 1250 followers on Instagram now.", "followers", "1250"),
    ("I'm now at 600 followers, which is a nice milestone!", "followers", "600"),
    ("We've got 20 dozen eggs stocked up in the fridge right now.", "dozen eggs", "20"),
    ("I just reached 500 followers last week.", "followers", "500"),
])
def test_wider_state_counts(text, subject, value):
    states = [q for q in extract_quantities(text) if q["kind"] == "state"]
    assert [(st["subject"], st["verb"], st["object"]) for st in states] == [(subject, "count_is", value)]


def test_state_count_skips_units_and_times():
    assert [q for q in extract_quantities("I've got 2 hours left before the show.") if q["kind"] == "state"] == []



# --- Sprint 4b (ROADMAP item 5b): precision before injection ------------------------------------
# Questions and turns below are paraphrases written for these tests, not benchmark text.

from hermes_memory.quantities import select_rows  # noqa: E402


def _srow(value, *, unit="usd", item="", summary="", mention="event", event_date=None, t=1, span=None):
    row = _row(value, unit=unit, item=item, mention=mention, event_date=event_date, t=t, span=span)
    row["summary"] = summary
    return row


def test_used_to_habits_are_not_events():
    assert _events("I used to swim laps four times a week, each time for 2 hours.") == []


def test_each_time_durations_are_not_one_event():
    assert [e for e in _events("I go running on Sundays, each time for 3 hours.") if e["unit"] == "hour"] == []


@pytest.mark.parametrize("text", [
    "I've managed to finish two podcasts series in the last five weeks.",
    "I've read four novels over the past three weeks.",
])
def test_a_time_window_is_not_an_event_duration(text):
    assert [e for e in _events(text) if e["unit"] in ("week", "day", "hour", "minute")] == []


def test_can_manage_is_a_plan_not_an_event():
    assert _events("I think I can manage to finish the next one in 4-6 weeks.") == []


def test_last_time_marks_a_recap():
    [ev] = _events("I bought him a cooking class voucher last time, which was $90.")
    assert ev["mention"] == "recap"


def test_router_exceeding_a_target_is_not_a_sum():
    assert classify_aggregate("How many minutes did I beat my goal by, or exceed it, in the 10k?").route == "lookup"
    assert classify_aggregate("How many minutes did I exceed my target time by in the half marathon?").route == "lookup"


def test_router_total_number_of_days_is_a_duration_sum():
    q = classify_aggregate("What is the total number of days I spent in Lisbon and Porto?")
    assert q.route == "sum" and q.unit_class == "duration" and q.target_unit == "day"


def test_router_splits_named_items_and_keeps_for_and_at_as_context():
    q = classify_aggregate("What is the total cost of the dog leash, the water bowl and the chew toy I got for Rex?")
    assert len(q.groups) == 3
    items = [set(g[0]) for g in q.groups]
    assert {"leash"} <= items[0] and {"bowl"} <= items[1] and {"chew", "toy"} <= items[2]
    assert "rex" not in items[2] and "rex" in q.groups[2][1]
    assert q.multi is True
    single = classify_aggregate("How much did I spend on a vintage lamp?")
    assert len(single.groups) == 1 and single.multi is False


def test_select_rows_needs_every_named_item_or_abstains():
    q = classify_aggregate("What is the total amount I spent on the rain jacket and the hiking poles?")
    jacket = _srow(120, item="rain jacket", summary="I bought a rain jacket for $120.", t=1)
    assert select_rows(q, [jacket]) == []
    poles = _srow(60, item="hiking poles", summary="The hiking poles were $60.", t=2)
    assert [r["amount"] for r in select_rows(q, [jacket, poles])] == [Decimal(120), Decimal(60)]


def test_select_rows_drops_a_row_that_only_names_the_context():
    q = classify_aggregate("What is the total cost of the dog leash and the chew toy I got for Rex?")
    rows = [_srow(25, item="dog leash", summary="The dog leash was $25.", t=1),
            _srow(8, item="chew toy rex", summary="I got a chew toy for Rex for $8.", t=2),
            _srow(70, item="dog bed rex", summary="I also got a new dog bed for Rex, it was $70.", t=3)]
    assert sorted(int(r["amount"]) for r in select_rows(q, rows)) == [8, 25]


def test_select_rows_a_place_is_not_the_thing_asked_for():
    q = classify_aggregate("How much cashback did I earn at FreshCo last Friday?")
    rows = [_srow(60, item="groceries freshco friday", summary="I spent $60 on groceries at FreshCo last Friday.")]
    assert select_rows(q, rows) == []


def test_select_rows_a_total_over_one_row_abstains():
    q = classify_aggregate("How much money did I spend on board games in total?")
    one = _srow(45, item="board games", summary="I bought two board games for $45.", t=1)
    assert select_rows(q, [one]) == []
    two = _srow(30, item="board game", summary="Another board game cost me $30.", t=2)
    assert len(select_rows(q, [one, two])) == 2
    plain = classify_aggregate("How much did I spend on a vintage lamp?")
    lamp = _srow(80, item="vintage lamp", summary="The vintage lamp was $80.")
    assert len(select_rows(plain, [lamp])) == 1


def test_select_rows_across_all_events_is_a_total_cue():
    q = classify_aggregate("How many times did I ride the ferris wheel across all the fairs I went to?")
    one = _srow(2, unit="count", item="ferris wheel", summary="I rode the ferris wheel twice.")
    assert select_rows(q, [one]) == []


def test_running_totals_follow_the_stated_date_before_the_session_time():
    rows = [_row(6, unit="count", item="wore boots", mention="running_total", event_date=date(2026, 5, 29), t=2),
            _row(4, unit="count", item="worn boots", mention="running_total", event_date=date(2026, 5, 27), t=6)]
    [kept] = collapse_restatements(rows)
    assert kept["count_value"] == Decimal(6)


def test_an_event_that_restates_the_running_total_collapses_into_it():
    rows = [_row(2, unit="count", item="weve met up already", mention="running_total", t=1),
            _row(2, unit="count", item="weve met up before", t=2)]
    assert len(collapse_restatements(rows)) == 1




def test_a_dash_starts_a_new_clause_for_the_habit_check():
    [ev] = _events("It shows what a team can do - we raised $900 for the hospital.")
    assert ev["amount"] == Decimal(900)
