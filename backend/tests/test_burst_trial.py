"""Offline service backlog, isolation and measurement regressions."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta

import httpx
import pytest
from match_cases import register

from app import burst_trial as trial
from app import news_loop as loop
from app.db import Database, stamp, time_of


def test_batch_connection_rollback_thread_and_release(tmp_path):
    db = Database(tmp_path / "batch.db", demo=True)

    def other():
        with db.transaction(True) as c:
            assert c is not first
            c.execute("UPDATE service_state SET mode='demo'")

    with db.batch_connection():
        with db.transaction() as first:
            assert first.in_transaction
        assert not first.in_transaction
        with pytest.raises(RuntimeError, match="Nested"), db.batch_connection():
            pass
        with pytest.raises(ValueError, match="rollback"), db.transaction(True) as c:
            assert first is c
            c.execute("UPDATE service_state SET mode='live'")
            raise ValueError("rollback")
        assert not first.in_transaction
        with db.transaction() as check:
            assert check.execute("select mode from service_state").fetchone()[0] == "demo"
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(other).result(timeout=10)
    with pytest.raises(sqlite3.ProgrammingError):
        first.execute("SELECT 1")
    with db.transaction() as later:
        assert later is not first


def test_batch_aborted_still_closes(tmp_path):
    db = Database(tmp_path / "batch.db")
    with pytest.raises(KeyboardInterrupt), db.batch_connection(), db.transaction() as first:
        raise KeyboardInterrupt
    with pytest.raises(sqlite3.ProgrammingError):
        first.execute("select 1")
    with db.batch_connection(), db.transaction() as c:
        assert c.execute("pragma foreign_keys").fetchone()[0] == 1


def test_only_runnable_articles_allow_fast_batches(tmp_path):
    db = Database(tmp_path / "queue.db")
    sid = db.source("Test", "official", "https://example.org/feed", 1)
    at = time_of()
    future = at + timedelta(seconds=90)
    assert not loop.ready_backlog(db, at)
    db.save_batch(sid, trial.articles(1, stamp(future)), now=at)
    assert not loop.ready_backlog(db, at)
    assert loop.ready_backlog(db, future)
    item = db.claim_next(future, lease_seconds=30)
    assert not loop.ready_backlog(db, future)
    assert loop.ready_backlog(db, future + timedelta(seconds=30))
    db.mark_failure(
        item["article_id"], 1, "timeout", now=future, retry_at=future + timedelta(seconds=45)
    )
    assert not loop.ready_backlog(db, future + timedelta(seconds=44))
    assert loop.ready_backlog(db, future + timedelta(seconds=45))


@pytest.mark.parametrize("bounded", [False, True])
def test_budget_scheduling_and_feed_cadence(tmp_path, monkeypatch, bounded):
    db = Database(tmp_path / "test.db", demo=True)
    register(db)
    db.elapsed = lambda: 0
    feed = trial.Replay(
        db, db.source("Agency", "official", "https://example.org/test", 1), trial.articles(3, stamp())
    )
    calls = []
    monkeypatch.setattr(loop, "available_index", lambda db: nullcontext(None))

    def send(request):
        assert not db._batch.connection.in_transaction
        return trial.model(request)

    meter = loop.Meter(trial.CFG, db, 100, httpx.MockTransport(send))
    report = loop.run(
        db,
        meter,
        ("chip",),
        jobs=1,
        rounds=4,
        interval=60,
        output=tmp_path / "test.json",
        trial=bounded,
        feeds_factory=lambda *a, **k: nullcontext(feed),
        sleep=calls.append,
    )
    assert [row["poll"] for row in report["cycles"]] == (
        [True] * 4 if bounded else [True, False, False, True]
    )
    assert 0 < calls[0] <= 60 and len(calls) == (3 if bounded else 1)
    assert feed.count == (4 if bounded else 2)
    assert report["cycles"][-1]["articles"] == {"done": 3}


def test_quota_does_not_spin(tmp_path, monkeypatch):
    from dataclasses import replace

    db = Database(tmp_path / "test.db", demo=True)
    register(db)
    db.elapsed = lambda: 0
    feed = trial.Replay(
        db, db.source("Agency", "official", "https://example.org/test", 1), trial.articles(3, stamp())
    )
    monkeypatch.setattr(loop, "available_index", lambda db: nullcontext(None))
    meter = loop.Meter(replace(trial.CFG, daily_limit=0), db, 100, httpx.MockTransport(trial.model))
    waits = []
    result = loop.run(
        db,
        meter,
        ("chip",),
        jobs=1,
        rounds=2,
        interval=60,
        output=tmp_path / "status.json",
        feeds_factory=lambda *a, **k: nullcontext(feed),
        sleep=waits.append,
    )
    assert waits == [60] and all(r["stop"] == "budget" for r in result["cycles"])
    assert not meter.ids and loop.ready_backlog(db)


def test_measurement_and_two_sessions(tmp_path):
    row = trial.replay(tmp_path / "demo", 10, True, stamp(time_of() - timedelta(seconds=10)))
    assert row["auto"] == 139 and row["ask"] == 10 and row["peak"] == 10
    assert row["actions"] == {"create": 10}
    assert row["matches"] == {"direct": 10, "unrelated": 90}
    assert len({q["wave"] for q in row["questions"]}) == 5
    assert all(q["ok"] for q in row["questions"])
    assert all(r["stored"] <= r["claim"] <= r["card"] <= r["decided"] for r in row["rows"])


def test_percentile_uses_nearest_rank():
    assert trial.stats(range(1, 101)) == {"n": 100, "median_ms": 50.5, "p95_ms": 95, "max_ms": 100}
    with pytest.raises(ValueError, match="missing"):
        trial.stats([])


def test_default_budget_stops_and_restart_drains_only_remaining(tmp_path):
    db = trial.Store(tmp_path / "limited.db", demo=True)
    source = trial.setup(db)
    db.order = []
    db.launch = lambda i: None
    db.elapsed = lambda: 0
    feed = trial.Replay(db, source, trial.articles(20, stamp()))

    def once():
        meter = loop.Meter(trial.CFG, db, 200, httpx.MockTransport(trial.model), purpose="auto")
        return loop.run(
            db,
            meter,
            trial.COMPANIES,
            rounds=6,
            jobs=4,
            interval=60,
            output=tmp_path / "status.json",
            feeds_factory=lambda *a, **k: nullcontext(feed),
            sleep=lambda _: None,
        )

    first = once()
    assert first["cycles"][-1]["articles"] == {"pending": 7, "done": 13}
    assert len(first["requests"]) == 181
    assert loop.ready_backlog(db)
    second = once()
    assert second["cycles"][-1]["articles"] == {"done": 20}
    assert len(second["requests"]) == 98 and not loop.ready_backlog(db)
    assert sorted(db.order) == list(range(1, 21))
    with db.transaction() as c:
        assert c.execute("select count(*) from event_versions").fetchone()[0] == 20
        assert c.execute("select count(*) from event_companies where state='done'").fetchone()[0] == 200


def test_mixed_results_in_same_batch(tmp_path):
    from contextlib import closing

    from test_news_loop import CARD, LINKED, NoFeeds
    from test_pipeline import CFG, DUP, FOLLOW, LABEL, VECTOR, Stub, T, add

    from app.filing_index import FilingIndex

    db = Database(tmp_path / "mixed.db", demo=True)
    register(db)
    db.source("Agency", "official", "https://example.org/test", 1)
    db.source("Paper", "news", "https://example.org/paper", 15)
    for i in range(10):
        add(db, f"Export policy {i}", source=2 if i == 1 else 1)
    stub = Stub()
    stub.replies = [
        LABEL,
        CARD,
        VECTOR,
        LINKED,
        LABEL,
        DUP,
        LABEL,
        FOLLOW,
        CARD | {"title_ko": "미국 반도체 수출 규정 정정"},
        VECTOR,
        LINKED,
    ]
    stub.replies.extend([dict(LABEL, type="해설")] * 7)
    with closing(FilingIndex(db, model="emb", dimension=3)) as index:
        index.index_version("chip", "report", 1, embed=lambda _: VECTOR)
        with db.batch_connection():
            batch = loop.cycle(
                db,
                NoFeeds(),
                loop.Meter(CFG, db, 100, httpx.MockTransport(stub.send)),
                index,
                ("chip",),
                jobs=10,
                now=T,
            )
    assert [row.get("action", row["state"]) for row in batch["processed"]] == [
        "create",
        "attach",
        "update",
    ] + ["excluded"] * 7
    assert batch["events"] == 1 and batch["matches"] == {"indirect": 1} and not stub.replies
    assert not loop.ready_backlog(db, T)
