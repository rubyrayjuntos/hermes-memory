"""Sharding, per-stage profiling and the extraction drain gate for the LME ingest."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from scripts.lme_ingest_tools import (
    CLAIMS_MISSING_VEC_SQL,
    EXTRACTION_BACKLOG_SQL,
    ExtractionDrainTimeout,
    StageProfiler,
    install_ingest_profiler,
    merge_checkpoints,
    select_shard,
    shard_checkpoint_path,
    wait_for_extraction_drain,
)


def _dataset(n=500):
    return [{"question_id": f"q{i:03d}"} for i in range(1, n + 1)]


@pytest.mark.parametrize("k", [1, 2, 3, 4, 5, 6, 7])
def test_shards_cover_every_question_exactly_once(k):
    data = _dataset()
    seen: list[str] = []
    for i in range(k):
        rows = select_shard(data, k, i)
        assert all(1 <= order <= 500 for order, _ in rows)
        seen.extend(q["question_id"] for _, q in rows)
    assert sorted(seen) == sorted(q["question_id"] for q in data)
    assert len(seen) == len(set(seen))


def test_shard_keeps_dataset_order_numbers_for_owner_names():
    rows = select_shard(_dataset(10), 3, 1)
    assert [order for order, _ in rows] == [2, 5, 8]
    assert [q["question_id"] for _, q in rows] == ["q002", "q005", "q008"]


@pytest.mark.parametrize("k,i", [(0, 0), (3, 3), (3, -1)])
def test_bad_shard_arguments_are_refused(k, i):
    with pytest.raises(ValueError):
        select_shard(_dataset(5), k, i)


def test_shard_checkpoints_are_separate_files(tmp_path):
    base = tmp_path / "lme_full_ingest_checkpoint.json"
    assert shard_checkpoint_path(base, 1, 0) == base
    paths = {shard_checkpoint_path(base, 4, i) for i in range(4)}
    assert len(paths) == 4
    assert shard_checkpoint_path(base, 4, 2).name == "lme_full_ingest_checkpoint.shard2of4.json"


def test_merge_checkpoints_unions_and_refuses_overlap():
    a = {"done": {"q1": {"order": 1}}, "owner_map": {"q1": "o1"},
         "embed_cache": {"cache_sha256": "ab" * 32, "hits": 3, "misses": 1}}
    b = {"done": {"q2": {"order": 2}}, "owner_map": {"q2": "o2", "q9": "o9"},
         "embed_cache": {"cache_sha256": "ab" * 32, "hits": 5, "misses": 2}}
    merged = merge_checkpoints([a, b])
    assert set(merged["done"]) == {"q1", "q2"}
    assert merged["owner_map"]["q9"] == "o9"
    assert merged["embed_cache"]["hits"] == 8 and merged["embed_cache"]["misses"] == 3
    with pytest.raises(ValueError, match="q1"):
        merge_checkpoints([a, {"done": {"q1": {"order": 1}}, "owner_map": {}}])
    with pytest.raises(ValueError, match="cache"):
        merge_checkpoints([a, dict(b, embed_cache={"cache_sha256": "cd" * 32})])


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_profiler_times_async_stages_without_double_counting_nested_embeds():
    clock = _Clock()
    prof = StageProfiler(clock=clock)

    class Emb:
        async def embed_texts(self, texts, as_query=False):
            clock.t += 0.5
            return [[0.0]] * len(texts)

        async def embed_text(self, text, as_query=False):
            return (await self.embed_texts([text]))[0]

    emb = Emb()
    prof.wrap_async(emb, "embed_text", "embed_single", group="embed")
    prof.wrap_async(emb, "embed_texts", "embed_batch", group="embed")
    asyncio.run(emb.embed_text("a"))
    asyncio.run(emb.embed_texts(["a", "b"]))
    report = prof.report(landed_turns=2)
    assert report["stages"]["embed_single"]["calls"] == 1
    assert report["stages"]["embed_single"]["seconds"] == pytest.approx(0.5)
    assert report["stages"]["embed_batch"]["calls"] == 1
    assert report["stages"]["embed_batch"]["ms_per_landed_turn"] == pytest.approx(250.0)


def test_profiler_records_questions_and_holds_no_text():
    clock = _Clock()
    prof = StageProfiler(clock=clock)
    prof.question("q1", landable=4, seconds=2.0)
    report = prof.report(landed_turns=4)
    assert report["questions"] == [{"question_id": "q1", "landable": 4, "seconds": 2.0,
                                    "ms_per_turn": 500.0}]
    assert "overlap" in report["note"]
    json.dumps(report)


def test_install_ingest_profiler_wraps_the_write_path_stages(monkeypatch):
    calls = []

    class Store:
        async def insert_turn(self, *a, **k):
            calls.append("insert")
            return (1, True)

        async def outbox_add(self, *a, **k):
            return (1, 0)

    class Emb:
        async def embed_texts(self, texts, as_query=False):
            return [None] * len(texts)

        async def embed_text(self, text, as_query=False):
            return None

    class Prov:
        def __init__(self):
            self.store = Store()
            self.embedder = Emb()

        async def _link_turn_flower(self, *a, **k):
            return None

    import hermes_memory.extraction_worker as ew

    async def fake_once(*a, **k):
        return 1

    monkeypatch.setattr(ew, "run_extraction_once", fake_once)
    prov = Prov()
    prof = StageProfiler()
    install_ingest_profiler(prov, prof)
    asyncio.run(prov.store.insert_turn())
    asyncio.run(prov._link_turn_flower())
    asyncio.run(ew.run_extraction_once())
    stages = prof.report(landed_turns=1)["stages"]
    assert stages["insert_turn"]["calls"] == 1
    assert stages["graph_flower"]["calls"] == 1
    assert stages["extraction_iteration"]["calls"] == 1
    assert calls == ["insert"]
    # Installing twice does not stack wrappers.
    install_ingest_profiler(prov, prof)
    asyncio.run(prov.store.insert_turn())
    assert prof.report(landed_turns=1)["stages"]["insert_turn"]["calls"] == 2


def test_extraction_gate_waits_for_jobs_and_fact_vectors():
    seq = iter([
        {"pending_jobs": 3, "parked_jobs": 0, "claims_missing_vec": 2},
        {"pending_jobs": 0, "parked_jobs": 0, "claims_missing_vec": 1},
        {"pending_jobs": 0, "parked_jobs": 0, "claims_missing_vec": 0},
    ])

    async def counts():
        return next(seq)

    async def no_sleep(_):
        return None

    out = asyncio.run(wait_for_extraction_drain(counts, max_wait_s=60, poll_s=0.1,
                                                sleep=no_sleep, clock=iter(range(100)).__next__))
    assert out == {"pending_jobs": 0, "parked_jobs": 0, "claims_missing_vec": 0}


def test_extraction_gate_fails_closed_on_timeout():
    async def counts():
        return {"pending_jobs": 0, "parked_jobs": 2, "claims_missing_vec": 4}

    async def no_sleep(_):
        return None

    ticks = iter([0, 10, 20, 30, 40, 50, 61, 70])
    with pytest.raises(ExtractionDrainTimeout) as info:
        asyncio.run(wait_for_extraction_drain(counts, max_wait_s=60, poll_s=1,
                                              sleep=no_sleep, clock=ticks.__next__))
    assert info.value.counts["parked_jobs"] == 2
    assert "claims_missing_vec=4" in str(info.value)


def test_gate_sql_scopes_by_owner_and_excludes_capture_jobs():
    assert "owner = $1" in EXTRACTION_BACKLOG_SQL
    assert "'extract_rules'" in EXTRACTION_BACKLOG_SQL
    assert "'capture'" not in EXTRACTION_BACKLOG_SQL
    assert "fact_vec IS NULL" in CLAIMS_MISSING_VEC_SQL
    assert "owner = $1" in CLAIMS_MISSING_VEC_SQL


def test_profile_question_list_is_committed_ids_only():
    repo = Path(__file__).resolve().parents[1]
    data = json.loads((repo / "docs/evals/longmemeval/500_run/profile_8_questions.json").read_text())
    assert len(data["question_ids"]) == 8
    assert len(set(data["question_ids"])) == 8
    assert set(data) <= {"selection", "question_ids", "question_types", "source"}


def test_gate_sql_keeps_live_final_attempt_leases_pending():
    sql = EXTRACTION_BACKLOG_SQL
    assert "status = 'leased' AND (attempts < $2 OR lease_expires_at > now())" in sql
    assert "lease_expires_at <= now()" in sql


def test_queue_idle_waits_for_in_flight_items():
    from scripts.lme_ingest_tools import QueueNotIdle, await_queue_idle

    async def run():
        q: asyncio.Queue = asyncio.Queue()
        q.put_nowait("turn")
        q.get_nowait()

        async def finish():
            await asyncio.sleep(0.01)
            q.task_done()

        task = asyncio.create_task(finish())
        await await_queue_idle(q, timeout_s=1.0)
        assert task.done()
        q.put_nowait("stuck")
        with pytest.raises(QueueNotIdle):
            await await_queue_idle(q, timeout_s=0.01)

    asyncio.run(run())


def test_reconcile_drops_checkpointed_questions_whose_rows_were_lost():
    from scripts.lme_ingest_tools import reconcile_done

    done = {
        "q1": {"owner": "o1", "owner_landed_count": 10},
        "q2": {"owner": "o2", "owner_landed_count": 8},
        "q3": {"owner": "o3", "owner_landed_count": 5},
        "q4": {"owner": "o4"},
    }
    landed = {"o1": 10, "o2": 7}
    backlog = {"o1": {"pending_jobs": 0, "claims_missing_vec": 0},
               "o3": {"pending_jobs": 0, "claims_missing_vec": 0},
               "o4": {"pending_jobs": 1, "claims_missing_vec": 0}}
    stale = reconcile_done(done, landed, backlog)
    assert stale == ["q2", "q3", "q4"]


def test_profiler_records_drain_fields_for_done_and_failed_questions():
    prof = StageProfiler(clock=_Clock())
    prof.question("q1", landable=4, seconds=2.0, drain_wait_s=1.5, queue_wait_s=0.1,
                  extraction_wait_s=0.4, claims_missing_vec=0, pending_jobs=0, parked_jobs=0,
                  live_embed_failed=0)
    prof.question_failed("q2", reason="extraction_stuck", landable=5, seconds=61.0,
                         drain_wait_s=2.0, extraction_wait_s=59.0, claims_missing_vec=7,
                         pending_jobs=0, parked_jobs=0, live_embed_failed=3)
    report = prof.report(landed_turns=4)
    assert report["questions"][0]["drain_wait_s"] == 1.5
    assert report["questions"][0]["claims_missing_vec"] == 0
    (failed,) = report["failed_questions"]
    assert failed == {"question_id": "q2", "reason": "extraction_stuck", "landable": 5,
                      "seconds": 61.0, "drain_wait_s": 2.0, "extraction_wait_s": 59.0,
                      "claims_missing_vec": 7, "pending_jobs": 0, "parked_jobs": 0,
                      "live_embed_failed": 3}
    assert report["failed_count"] == 1
    json.dumps(report)


def test_failed_question_reason_is_a_short_code_never_free_text():
    prof = StageProfiler(clock=_Clock())
    with pytest.raises(ValueError, match="reason"):
        prof.question_failed("q", reason="the user said something private", landable=1, seconds=1)


def test_extraction_gate_fails_early_when_jobs_are_done_but_vectors_are_missing():
    async def counts():
        return {"pending_jobs": 0, "parked_jobs": 0, "claims_missing_vec": 4}

    async def no_sleep(_):
        return None

    ticks = iter(range(0, 1000, 10))
    with pytest.raises(ExtractionDrainTimeout) as info:
        asyncio.run(wait_for_extraction_drain(counts, max_wait_s=1800, poll_s=1, stuck_after_s=60,
                                              sleep=no_sleep, clock=ticks.__next__))
    assert info.value.reason == "extraction_stuck"
    assert info.value.counts["claims_missing_vec"] == 4
    assert "reason=extraction_stuck" in str(info.value)


def test_extraction_gate_does_not_call_it_stuck_while_jobs_are_still_live():
    seq = iter([{"pending_jobs": 2, "parked_jobs": 0, "claims_missing_vec": 1}] * 30
               + [{"pending_jobs": 0, "parked_jobs": 0, "claims_missing_vec": 0}])

    async def counts():
        return next(seq)

    async def no_sleep(_):
        return None

    out = asyncio.run(wait_for_extraction_drain(counts, max_wait_s=1800, poll_s=1, stuck_after_s=60,
                                                sleep=no_sleep, clock=iter(range(0, 10000, 10)).__next__))
    assert out["claims_missing_vec"] == 0


def test_extraction_gate_timeout_reason_is_distinct_from_stuck():
    async def counts():
        return {"pending_jobs": 3, "parked_jobs": 0, "claims_missing_vec": 1}

    async def no_sleep(_):
        return None

    with pytest.raises(ExtractionDrainTimeout) as info:
        asyncio.run(wait_for_extraction_drain(counts, max_wait_s=60, poll_s=1, stuck_after_s=30,
                                              sleep=no_sleep, clock=iter(range(0, 1000, 20)).__next__))
    assert info.value.reason == "extraction_timeout"


def test_merge_checkpoints_sums_live_failures():
    a = {"done": {}, "owner_map": {}, "embed_cache": {"cache_sha256": "ab" * 32, "hits": 1,
                                                       "misses": 1, "live_failed": 2}}
    b = {"done": {}, "owner_map": {}, "embed_cache": {"cache_sha256": "ab" * 32, "hits": 1,
                                                       "misses": 1, "live_failed": 3}}
    assert merge_checkpoints([a, b])["embed_cache"]["live_failed"] == 5
