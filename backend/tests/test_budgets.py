"""Offline 6.5-A checks. No network, real SQLite transactions and worker."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier

import httpx
import pytest
import test_pipeline
from test_news_loop import CARD, LINKED, tick
from test_pipeline import CFG, LABEL, VECTOR, Stub, T, add, rows

from app import db as storage
from app.budgets import allowances
from app.news_loop import Meter
from app.rngd import RngdClient, RngdError, RngdSettings

db = test_pipeline.db
index = test_pipeline.index


def make(db, stub, purpose, total=20, cap=80):
    return Meter(
        replace(CFG, daily_limit=total), db, cap, httpx.MockTransport(stub.send), purpose=purpose
    )


@pytest.mark.parametrize("total", [0, 1, 9, 10, 50, 4999, 5000, 10000])
def test_split(total):
    plan = allowances(total)
    assert sum(plan.values()) == total and plan["reserve"] * 10 >= total
    assert allowances(5000) == {"setup": 1000, "auto": 3000, "ask": 500, "reserve": 500}
    assert allowances(RngdSettings.daily_limit)["ask"] == 1000


def test_isolation_restart_and_cap(db):
    stub = Stub()
    stub.replies = [VECTOR] * 20
    m = make(db, stub, "auto")
    with m.maintenance():
        assert m.room() == 4
        for _ in range(4):
            m.embed("test")
        with pytest.raises(RngdError, match="quota_exhausted"):
            m.embed("extra")
    assert m.room() == 12
    for _ in range(12):
        m.embed("test")
    reopened = make(storage.Database(db.path, demo=True), stub, "auto")
    assert reopened.room() == 0
    with pytest.raises(RngdError, match="quota_exhausted"):
        reopened.embed("extra")
    q = make(db, stub, "ask")
    assert q.room() == 2
    q.embed("test")
    q.embed("test")
    assert len(stub.requests) == 18 and q.room() == 0
    assert rows(db, "select task,count(*) from model_calls group by task order by task") == [
        ("ask:embed", 2),
        ("auto:embed", 12),
        ("setup:embed", 4),
    ]


def test_old_calls_and_started_protect_questions(db):
    stub = Stub()
    legacy = make(db, stub, None)
    for _ in range(16):
        legacy._reserve("embed", "emb", 0)
    assert [make(db, stub, p).room() for p in ("setup", "auto", "ask")] == [0, 0, 2]
    with pytest.raises(RngdError, match="quota_exhausted"):
        make(db, stub, "auto").embed("blocked")
    assert not stub.requests


def test_last_slot(db):
    barrier = Barrier(2)

    def go(_):
        stub = Stub()
        stub.replies = [VECTOR]
        m = make(db, stub, "ask", 10)
        barrier.wait(timeout=10)
        try:
            m.embed("test")
        except RngdError as e:
            assert e.code == "quota_exhausted"
        return len(stub.requests)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(go, range(2))) == [0, 1]
    assert rows(db, "select count(*) from model_calls") == [(1,)]


def test_timeout_retry_is_charged(db, monkeypatch):
    monkeypatch.setattr("app.rngd.sleep", lambda _: None)
    sent = []

    def fail(req):
        sent.append(req)
        raise httpx.ReadTimeout("test")

    m = RngdClient(
        replace(CFG, daily_limit=20, max_retries=2),
        db=db,
        purpose="ask",
        transport=httpx.MockTransport(fail),
    )
    with pytest.raises(RngdError, match="quota_exhausted"):
        m.generate("test")
    assert len(sent) == 2
    assert rows(db, "select task,outcome from model_calls order by id") == [
        ("ask:generate", "timeout"),
        ("ask:generate.retry1", "timeout"),
    ]


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        at = datetime(2026, 12, 27, 14, 59, 59, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.at.astimezone(tz)

    monkeypatch.setattr(storage, "datetime", Clock)
    return Clock


def test_next_tick_and_new_question_only(db, index, clock):
    add(db, "Export rule")
    stub = Stub()
    m = make(db, stub, "auto")
    q = make(db, stub, "ask")
    for _ in range(12):
        m._reserve("embed", "emb", 0)
    for _ in range(2):
        q._reserve("generate", "gen", 0)
    assert tick(db, m, index)["stop"] == "budget"
    assert rows(db, "select state,tries from articles") == [("pending", 0)]
    with pytest.raises(RngdError, match="quota_exhausted"):
        q.generate("old")
    assert not stub.requests
    stub.replies = [LABEL, CARD, VECTOR, LINKED, {"answer": "ok"}]
    clock.at += timedelta(seconds=1)
    assert tick(db, m, index, now=T + timedelta(seconds=60))["matches"] == {"indirect": 1}
    assert len(stub.requests) == 4
    q.generate("new")
    assert len(stub.requests) == 5 and stub.requests[-1]["messages"][-1]["content"] == "new"
    assert m.room() == 8 and q.room() == 1


@pytest.mark.parametrize("slots", [2, 3])
def test_mid_match_exhaustion_keeps_pending(db, index, clock, slots):
    add(db, "Export rule")
    stub = Stub()
    stub.replies = [LABEL, CARD] + ([VECTOR] if slots == 3 else [])
    m = make(db, stub, "auto")
    for _ in range(12 - slots):
        m._reserve("generate", "gen", 0)
    worker = stub.worker(db, index=index, match_version=9)
    worker.client = m
    assert worker.run_once(now=T)["companies"] == {"chip": "pending"}
    assert rows(db, "select state from event_companies") == [("pending",)]
    clock.at += timedelta(seconds=1)
    stub.replies = [VECTOR, LINKED]
    result = tick(db, m, index, now=T + timedelta(seconds=60))
    assert result["calls"] == 2 and result["matches"] == {"indirect": 1}
    assert rows(db, "select count(*) from events") == [(1,)]


def test_service_rollover_rechecks_maintenance_and_releases_queue(
    db, index, clock, tmp_path, monkeypatch
):
    from contextlib import nullcontext

    from test_news_loop import NoFeeds

    from app import news_loop as loop

    add(db, "Export rule")
    stub = Stub()
    m = make(db, stub, "auto")
    for _ in range(12):
        m._reserve("generate", "gen", 0)
    with m.maintenance():
        for _ in range(4):
            m._reserve("embed", "emb", 0)
    budgets = []

    def check(idx, embed, *, budget):
        budgets.append(budget)
        assert m.purpose == "setup"
        if budget:
            m.embed("repair")
        return {"status": "ready" if budget else "incomplete", "attempts": int(bool(budget))}

    monkeypatch.setattr(loop, "repair", check)
    monkeypatch.setattr(loop, "available_index", lambda store: nullcontext(index))

    def advance(_):
        clock.at += timedelta(seconds=60)

    stub.replies = [VECTOR, LABEL, CARD, VECTOR, LINKED]
    report = loop.run(
        db,
        m,
        ("chip",),
        rounds=2,
        jobs=1,
        interval=60,
        output=tmp_path / "test.json",
        sleep=advance,
        feeds_factory=lambda *a, **kw: nullcontext(NoFeeds()),
    )
    before, after = report["cycles"]
    assert budgets == [0, 4]
    assert before["stop"] == "budget" and before["calls"] == 0
    assert after["calls"] == 4 and after["matches"] == {"indirect": 1}
    assert after["budget"]["remaining"] == {"setup": 3, "auto": 8, "ask": 2}
    assert len(stub.requests) == 5 and m.purpose == "auto"


def test_quota_denial_does_not_turn_third_attempt_into_failure(db):
    add(db, "Export rule")
    for tries in (1, 2, 3):
        job = db.claim_next(T)
        reason = "quota_exhausted" if tries == 3 else "error"
        assert db.mark_failure(job["article_id"], tries, reason, retry_at=T, now=T) == "pending"
    assert db.claim_next(T)["tries"] == 4
