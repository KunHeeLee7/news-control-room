"""6.4-A: persistent readiness, event time boundaries and duplicate notifications."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import httpx
import pytest
from fastapi.testclient import TestClient
from match_cases import register
from test_pipeline import CARD, CFG, FOLLOW, JUDGE, LABEL, VECTOR, Stub, T, add, rows

from app.db import Database, stamp
from app.filing_index import FilingIndex
from app.main import create_app
from app.pipeline import NewsWorker


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "wait.sqlite3", demo=True)
    db.source("Agency", "official", "https://example.org/a", 1)
    with db.transaction(write=True) as c:
        c.execute("INSERT INTO companies VALUES('chip','CHIP','반도체','Chip','[]')")
    yield db
    assert rows(db, "pragma integrity_check") == [("ok",)]
    assert rows(db, "pragma foreign_key_check") == []


def open_index(db):
    return closing(FilingIndex(db, model="emb", dimension=3))


def publish(worker, stub):
    add(worker.db, "Export policy")
    stub.replies.extend([LABEL, CARD])
    result = worker.run_once(now=T)
    assert result["companies"] == {"chip": "pending"}
    assert len(stub.requests) == 2
    return result["event_id"]


def put_version(db, index, n, offset):
    register(db, version=n, when=stamp(T + timedelta(seconds=offset)))
    index.index_version("chip", "report", n, embed=lambda _: VECTOR)


@pytest.mark.parametrize("correction", [False, True])
@pytest.mark.parametrize("seconds", [-1, 0, 1])
def test_event_boundary(db, correction, seconds):
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        event = publish(worker, stub)
        assert worker.waiting() == {(event, 1, "chip"): "missing_filing"}
        if correction:
            put_version(db, idx, 1, -3)
        put_version(db, idx, 2 if correction else 1, seconds)
        if not correction and seconds == 1:
            assert worker.filings_ready() is None
            assert worker.waiting() == {(event, 1, "chip"): "future_only"}
            assert len(stub.requests) == 2
            return
        stub.replies.extend([VECTOR, JUDGE])
        assert worker.filings_ready("chip")["companies"] == {"chip": "done"}
        expected = 2 if correction and seconds <= 0 else 1
        assert rows(db, "SELECT document_version,article_id FROM match_evidence") == [(expected, 1)]
        assert worker.filings_ready() is worker.run_once(now=T) is None
        assert len(stub.requests) == 4


def test_missing_index_restart_before_signal(db):
    stub = Stub()
    register(db)
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        event = publish(worker, stub)
        assert worker.waiting() == {(event, 1, "chip"): "index_incomplete"}
        assert worker.resume_one() is worker.filings_ready() is None
        token = rows(db, "SELECT match_id FROM event_companies")
        before = rows(db, "SELECT id,revision,changed_at FROM events")
        idx.index_version("chip", "report", 1, embed=lambda _: VECTOR)
    store = Database(db.path, demo=True)
    with open_index(store) as idx:
        worker = stub.worker(store, index=idx)
        stub.replies.extend([VECTOR, JUDGE])
        assert worker.run_once(now=T)["state"] == "resumed"
        assert worker.resume_one() is None and not worker.waiting()
        assert rows(db, "SELECT match_id FROM event_companies") == token
        assert rows(db, "SELECT id,revision,changed_at FROM events") == before
        assert rows(db, "SELECT count(*) FROM event_versions") == [(1,)]
        assert len(stub.requests) == 4
        with TestClient(create_app(store)) as client:
            assert client.get("/briefings?tickers=CHIP").json()["items"][0]["matches"]
            assert client.get("/events/" + event).status_code == 200


@pytest.mark.parametrize("seconds", [-1, 0, 1])
def test_correction_after_the_judgment(db, seconds):
    """Judge again only if the correction was out before the news, once a call is allowed."""
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        publish(worker, stub)
        put_version(db, idx, 1, -3)
        stub.replies.extend([VECTOR, JUDGE])
        assert worker.filings_ready()["companies"] == {"chip": "done"}
        before = rows(db, "SELECT * FROM event_companies")
        put_version(db, idx, 2, seconds)
        if seconds <= 0:
            spent = stub.worker(db, index=idx, settings=replace(CFG, daily_limit=4))
            assert spent.resume_one()["companies"] == {"chip": "pending"}
            assert rows(db, "SELECT * FROM event_companies") == before and len(stub.requests) == 4
            stub.replies.extend([VECTOR, JUDGE])
            assert worker.resume_one()["companies"] == {"chip": "done"}
        assert worker.resume_one() is None and not worker.waiting()
        cited = 2 if seconds <= 0 else 1
        assert rows(db, "SELECT match_id,document_version FROM match_evidence") == [(1, cited)]
        assert (rows(db, "SELECT * FROM event_companies") == before) is (seconds > 0)


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        (JUDGE | {"relation": None, "candidate_numbers": []}, "held"),
        (JUDGE | {"relation": "unrelated", "candidate_numbers": []}, "done"),
        (503, "failed"),
    ],
)
def test_no_retry_after_real_decision_or_error(db, reply, state):
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        publish(worker, stub)
        put_version(db, idx, 1, -1)
        stub.replies.extend([VECTOR, reply])
        assert worker.filings_ready()["companies"] == {"chip": state}
        put_version(db, idx, 2, 0)
        assert worker.filings_ready() is worker.resume_one() is None
        assert not worker.waiting() and len(stub.requests) == 4
        assert not rows(db, "SELECT * FROM match_evidence")


def test_simultaneous_signals(db):
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        publish(worker, stub)
        put_version(db, idx, 1, -1)
        stub.replies.extend([VECTOR, JUDGE])
        barrier = Barrier(2)

        def notify(_):
            barrier.wait(timeout=10)
            return worker.filings_ready()

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(notify, range(2)))
        assert sum(r is not None for r in results) == 1
        assert len(stub.requests) == 4 and rows(db, "select count(*) from match_evidence") == [(1,)]


def test_revision_change_while_generating(db):
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        publish(worker, stub)
        put_version(db, idx, 1, -1)
        stub.replies.extend([VECTOR, JUDGE])
        generate = worker.client.generate

        def change(prompt):
            other = Stub()
            add(db, "Correction")
            other.replies.extend([LABEL, FOLLOW, CARD | {"title_ko": "수출 기준 정정"}])
            assert other.worker(db, companies=[]).run_once(now=T)["revision"] == 2
            return generate(prompt)

        worker.client.generate = change
        assert worker.filings_ready()["companies"] == {"chip": "stale"}
        assert not rows(db, "select * from match_evidence")
        assert not worker.waiting()
        assert worker.filings_ready() is None
        worker.client.generate = generate
        stub.replies.extend([VECTOR, JUDGE])
        assert worker.resume_one()["revision"] == 2
        assert rows(db, "select article_id from match_evidence") == [(2,)]


def test_unknown_time_blocks_until_fixed(db):
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        event = publish(worker, stub)
        register(db, when="unknown")
        assert worker.waiting() == {(event, 1, "chip"): "invalid_source_or_time"}
        assert worker.resume_one() is None and len(stub.requests) == 2
        with db.transaction(write=True) as c:
            c.execute("UPDATE company_documents SET published_at=?", (stamp(T - timedelta(seconds=1)),))
        idx.index_version("chip", "report", 1, embed=lambda _: VECTOR)
        stub.replies.extend([VECTOR, JUDGE])
        assert worker.resume_one()["companies"] == {"chip": "done"}


def test_skip_unready_company_and_deduplicate(db):
    stub = Stub()
    register(db, company="cars", doc="car")
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx, companies=["chip", "cars"])
        add(db, "Policy")
        stub.replies.extend([LABEL, CARD])
        event = worker.run_once(now=T)["event_id"]
        assert worker.waiting() == {
            (event, 1, "chip"): "missing_filing",
            (event, 1, "cars"): "index_incomplete",
        }
        idx.index_version("cars", "car", 1, embed=lambda _: VECTOR)
        stub.replies.extend([VECTOR, JUDGE])
        assert worker.filings_ready("chip") is None
        assert worker.resume_one()["companies"] == {"cars": "done"}
        assert not worker.filings_ready("cars")
        assert worker.waiting() == {(event, 1, "chip"): "missing_filing"}
        assert len(stub.requests) == 4


def test_search_error_is_not_a_readiness_signal(db, monkeypatch):
    from app.filing_index import IndexUnavailable

    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        publish(worker, stub)
        put_version(db, idx, 1, -1)

        def broken(*args, **kwargs):
            raise IndexUnavailable("engine error")

        monkeypatch.setattr(idx, "search", broken)
        stub.replies.append(VECTOR)
        assert worker.resume_one()["companies"] == {"chip": "failed"}
        assert worker.resume_one() is worker.filings_ready() is None
        assert len(stub.requests) == 3


def test_correction_arrives_during_generation(db):
    stub = Stub()
    with open_index(db) as idx:
        worker = stub.worker(db, index=idx)
        publish(worker, stub)
        put_version(db, idx, 1, -1)
        stub.replies.extend([VECTOR, JUDGE, VECTOR, JUDGE])
        generate = worker.client.generate

        def swap(prompt):
            put_version(db, idx, 2, 0)
            return generate(prompt)

        worker.client.generate = swap
        assert worker.filings_ready()["companies"] == {"chip": "stale"}
        assert not rows(db, "select * from match_evidence")
        worker.client.generate = generate
        assert worker.resume_one()["companies"] == {"chip": "done"}
        assert rows(db, "select document_version from match_evidence") == [(2,)]
        assert worker.resume_one() is None


@pytest.mark.parametrize("broken", ["embeddings", "completions"])
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout, 401, 503])
def test_outage_fails_only_the_company_that_was_asked(db, failure, broken):
    """A failed request stays failed. Nobody asked about the other companies, so they wait."""
    names = ("chip", "cars", "food", "bank")
    asked = []
    down = [True]
    replies = [LABEL, CARD]

    def send(request):
        asked.append(request.url.path.rpartition("/")[2])
        if down[0] and asked[-1] == broken and not replies:
            if isinstance(failure, int):
                return httpx.Response(failure)
            raise failure("away", request=request)
        if asked[-1] == "embeddings":
            return httpx.Response(200, json={"data": [{"embedding": VECTOR}]})
        content = json.dumps(replies.pop(0) if replies else JUDGE)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    with open_index(db) as idx:
        for name in names:
            register(db, name, name + "-report")
            idx.index_version(name, name + "-report", 1, embed=lambda _: VECTOR)
        worker = NewsWorker(db, CFG, company_ids=names, index=idx, transport=httpx.MockTransport(send))
        add(db, "Export policy")
        first = worker.run_once(now=T)["companies"]
        assert first == {"chip": "failed"} | dict.fromkeys(names[1:], "pending")
        assert asked.count(broken) == (1 if broken == "embeddings" else 3)
        down[0] = False
        assert worker.resume_one()["companies"] == dict.fromkeys(names[1:], "done")
        assert worker.resume_one() is None
    assert rows(db, "SELECT company_id,state FROM event_companies ORDER BY company_id") == [
        ("bank", "done"),
        ("cars", "done"),
        ("chip", "failed"),
        ("food", "done"),
    ]
    assert rows(db, "SELECT count(*) FROM event_versions") == [(1,)]
