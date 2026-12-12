"""Prefetch with quantity_aggregate (spec 2026-12-03 §3.4, §4.5). No database: fake store."""
from __future__ import annotations

from decimal import Decimal

import pytest

from hermes_memory.config import HybridAgeConfig, load_config
from hermes_memory.provider import HybridAgeMemoryProvider
from hermes_memory.quantities import AggregateResult
from hermes_memory.tokens import count_tokens, injection_token_cap


class _Store:
    def __init__(self, n=8, value=Decimal(3)):
        self._n = n
        self.aggregate_calls = []
        self._value = value

    async def vector_search(self, _literal, _k, *, agent_identity=None):
        return [{
            "id": str(i), "src": "conversation", "similarity": 0.9 - i * 0.01,
            "content": f"seed turn number {i} about Space Mountain rides " + "word " * 120,
            "embedding": "[1,0]", "session_id": "s1",
            "ts": "2026-09-02T16:35:00+00:00",
        } for i in range(1, self._n + 1)]

    async def passports_for_conversations(self, _conv_ids):
        return []

    async def aggregate_quantities(self, owner, query):
        self.aggregate_calls.append((owner, query.route))
        return AggregateResult(route=query.route, item=" ".join(query.item_tokens[:3]), value=self._value,
                               unit="count", rows=1 if self._value is not None else 0,
                               span_ids=(101, 102) if self._value is not None else ())


class _Embedder:
    def __init__(self):
        self.batches = []

    async def embed_text(self, _text, *, as_query: bool = False):
        return [1.0, 0.0]

    async def embed_texts(self, texts, *, as_query: bool = False):
        self.batches.append((list(texts), as_query))
        return [[1.0, 0.0] for _ in texts]


def _provider(store=None, **cfg_kwargs):
    provider = HybridAgeMemoryProvider.__new__(HybridAgeMemoryProvider)
    provider.store = store or _Store()
    provider.pool = None
    provider.embedder = _Embedder()
    provider.config = HybridAgeConfig(embed_dim=2, min_similarity=0.5, **cfg_kwargs)
    provider._agent_identity = "agent-a"
    provider._last_recall_count = 0
    provider._recent_topics = []
    provider._recent_turns = []
    return provider


def test_quantity_aggregate_defaults_off():
    assert HybridAgeConfig().quantity_aggregate is False


def test_quantity_aggregate_reads_from_yaml_block(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text("hybrid_age:\n  quantity_aggregate: true\n  dsn: postgres://x@h/db_eval\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HYBRID_AGE_DSN", "postgres://x@h/db_eval")
    monkeypatch.chdir(tmp_path)
    assert load_config().quantity_aggregate is True


async def test_flag_off_issues_no_aggregate_and_bytes_match_today():
    store = _Store()
    off = await _provider(store)._aprefetch("How many times did I ride Space Mountain?")
    assert store.aggregate_calls == []
    assert "<aggregate" not in off


async def test_flag_on_count_question_injects_aggregate_inside_the_cap():
    store = _Store()
    # count is off by default (quantity_aggregate_routes); enable it to test the line itself.
    block = await _provider(store, quantity_aggregate=True,
                            quantity_aggregate_routes=["date_diff", "count"])._aprefetch(
        "How many times did I ride Space Mountain?")
    assert store.aggregate_calls == [("agent-a", "count")]
    assert '<aggregate op="count"' in block and 'value="3"' in block and 'spans="101,102"' in block
    assert block.index("<aggregate") < block.index("<span ")
    assert count_tokens(block) <= injection_token_cap(1200)


async def test_flag_on_lookup_question_issues_no_aggregate_statement():
    store = _Store()
    on = await _provider(store, quantity_aggregate=True)._aprefetch("What did I name my cat?")
    off = await _provider(_Store())._aprefetch("What did I name my cat?")
    assert store.aggregate_calls == []
    assert on == off


async def test_aggregate_line_carves_the_excerpt_budget_not_grows_it():
    store = _Store(n=12)
    on = await _provider(store, quantity_aggregate=True)._aprefetch("How many times did I ride Space Mountain?")
    off = await _provider(_Store(n=12))._aprefetch("How many times did I ride Space Mountain?")
    assert count_tokens(on) <= injection_token_cap(1200)
    assert on.count("<span ") <= off.count("<span ")


async def test_empty_date_diff_still_attaches_excerpts():
    # A date_diff miss keeps its "no stored quantity" line; a count / sum / latest miss injects
    # nothing (Sprint 4b, test_a_sum_miss_injects_nothing_and_matches_flag_off).
    store = _Store(value=None)
    block = await _provider(store, quantity_aggregate=True)._aprefetch(
        "How many days passed between my dentist visit and my eye exam?")
    assert 'value="none"' in block and "no stored quantity" in block
    assert "<span " in block


async def test_aggregate_failure_falls_back_to_plain_excerpts():
    class _Broken(_Store):
        async def aggregate_quantities(self, owner, query):
            raise RuntimeError("boom")

    on = await _provider(_Broken(), quantity_aggregate=True)._aprefetch("How many times did I ride Space Mountain?")
    off = await _provider(_Store())._aprefetch("How many times did I ride Space Mountain?")
    assert on == off



async def test_date_diff_embeds_the_two_event_phrases_and_reads_turn_dates():
    class _DateStore(_Store):
        def __init__(self):
            super().__init__()
            self.date_calls = []

        async def date_diff_from_turns(self, owner, query, vec_literals):
            self.date_calls.append((owner, query.item_phrases, len(vec_literals)))
            return AggregateResult(route="date_diff", item="workshop tomato", value=Decimal(6), unit="day",
                                   rows=2, span_ids=(7, 9))

    store = _DateStore()
    provider = _provider(store, quantity_aggregate=True)
    block = await provider._aprefetch(
        "How many days passed between the day I attended the workshop and the day I planted tomatoes?")
    assert store.aggregate_calls == []
    [(owner, phrases, n)] = store.date_calls
    assert owner == "agent-a" and n == 2 and len(phrases) == 2
    assert provider.embedder.batches and provider.embedder.batches[0][1] is True
    assert '<aggregate op="date_diff"' in block and 'value="6"' in block


# --- only the enabled routes inject (default: date_diff only) ------------------------------------

def test_quantity_aggregate_routes_defaults_to_date_diff_only():
    assert list(HybridAgeConfig().quantity_aggregate_routes) == ["date_diff"]


def test_quantity_aggregate_routes_reads_from_yaml_and_drops_unknown(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(
        "hybrid_age:\n  quantity_aggregate: true\n  quantity_aggregate_routes: [date_diff, sum, bogus]\n"
        "  dsn: postgres://x@h/db_eval\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HYBRID_AGE_DSN", "postgres://x@h/db_eval")
    monkeypatch.chdir(tmp_path)
    assert list(load_config().quantity_aggregate_routes) == ["date_diff", "sum"]


def test_quantity_aggregate_routes_reads_a_comma_string(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(
        "hybrid_age:\n  quantity_aggregate_routes: \"date_diff, count\"\n  dsn: postgres://x@h/db_eval\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HYBRID_AGE_DSN", "postgres://x@h/db_eval")
    monkeypatch.chdir(tmp_path)
    assert list(load_config().quantity_aggregate_routes) == ["date_diff", "count"]


@pytest.mark.parametrize("question", [
    "How many times did I ride Space Mountain?",
    "How much did I spend on coffee in total?",
    "How many hours did I spend playing games in total?",
    "How many bikes do I currently have?",
])
async def test_disabled_routes_issue_no_aggregate_and_match_flag_off(question):

    store = _Store()
    on = await _provider(store, quantity_aggregate=True)._aprefetch(question)
    off = await _provider(_Store())._aprefetch(question)
    assert store.aggregate_calls == []
    assert on == off
    assert "<aggregate" not in on


async def test_date_diff_still_injects_by_default_when_the_flag_is_on():
    class _DateStore(_Store):
        async def date_diff_from_turns(self, owner, query, vec_literals):
            return AggregateResult(route="date_diff", item="workshop tomato", value=Decimal(6), unit="day",
                                   rows=2, span_ids=(7, 9))

    block = await _provider(_DateStore(), quantity_aggregate=True)._aprefetch(
        "How many days passed between the day I attended the workshop and the day I planted tomatoes?")
    assert '<aggregate op="date_diff"' in block and 'value="6"' in block


async def test_enabling_count_route_restores_its_line():
    store = _Store()
    block = await _provider(store, quantity_aggregate=True,
                            quantity_aggregate_routes=["date_diff", "count"])._aprefetch(
        "How many times did I ride Space Mountain?")
    assert store.aggregate_calls == [("agent-a", "count")]
    assert '<aggregate op="count"' in block



# --- Sprint 4b: a count / sum / latest miss injects nothing; per-kind sum routes ------------------

async def test_a_sum_miss_injects_nothing_and_matches_flag_off():
    store = _Store(value=None)
    on = await _provider(store, quantity_aggregate=True,
                         quantity_aggregate_routes=["date_diff", "sum"])._aprefetch(
        "How much did I spend on coffee in total?")
    off = await _provider(_Store(value=None))._aprefetch("How much did I spend on coffee in total?")
    assert store.aggregate_calls == [("agent-a", "sum")]
    assert on == off and "<aggregate" not in on


def test_quantity_aggregate_routes_accepts_sum_money_and_sum_duration(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(
        "hybrid_age:\n  quantity_aggregate_routes: [date_diff, sum_money, count]\n  dsn: postgres://x@h/db_eval\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HYBRID_AGE_DSN", "postgres://x@h/db_eval")
    monkeypatch.chdir(tmp_path)
    assert list(load_config().quantity_aggregate_routes) == ["date_diff", "sum_money", "count"]


async def test_sum_money_route_does_not_enable_duration_sums():
    money_store, hours_store = _Store(), _Store()
    money = await _provider(money_store, quantity_aggregate=True,
                            quantity_aggregate_routes=["date_diff", "sum_money"])._aprefetch(
        "How much did I spend on coffee in total?")
    hours = await _provider(hours_store, quantity_aggregate=True,
                            quantity_aggregate_routes=["date_diff", "sum_money"])._aprefetch(
        "How many hours did I spend playing games in total?")
    assert money_store.aggregate_calls == [("agent-a", "sum")] and "<aggregate" in money
    assert hours_store.aggregate_calls == [] and "<aggregate" not in hours

