"""Exercise only temporary SQLite files. No external search, network or model is required."""

import sqlite3
import sys
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.main import create_app, create_demo_app
from app.seed_demo import seed

PRIVATE = r"fake-key-1234 C:\private\news.sqlite3"


@pytest.fixture
def db(tmp_path):
    return seed(tmp_path / "demo.sqlite3")


def state(db):
    with db.transaction() as c:
        return tuple(c.execute("SELECT * FROM service_state").fetchone())


def test_demo_factory_is_isolated_and_disposable(monkeypatch):
    monkeypatch.setitem(sys.modules, "app.vectors", None)
    monkeypatch.setitem(sys.modules, "chromadb", None)
    app = create_demo_app()
    with TestClient(app) as client:
        path = app.state.db.path
        assert path.is_file()
        assert client.get("/health").json() == {
            "status": "ok",
            "mode": "demo",
            "filing_search": "not_configured",
        }
        assert client.get("/events/gdp").status_code == 200
        assert client.get("/docs").status_code == 200
        paths = client.get("/openapi.json").json()["paths"]
        assert "/health" in paths and "/events/{id}" in paths
    assert not path.exists()


def test_new_live_database_and_missing_event(tmp_path):
    db = Database(tmp_path / "empty.sqlite3")
    before = state(db)
    with TestClient(create_app(db)) as client:
        health = client.get("/health")
        assert health.status_code == 200 and health.json()["mode"] == "live"
        for event_id in ["missing", "not-an-id", "fake-key-1234", "' OR 1=1 --"]:
            response = client.get("/events/" + event_id)
            assert response.status_code == 404
            assert response.json() == {"detail": "해당 소식을 찾을 수 없어요."}
        assert client.post("/events/missing").status_code == 405
    assert state(db) == before


def test_public_events_equal_db_without_changing_cursor(db):
    before = state(db)
    with db.transaction() as c:
        ids = [row[0] for row in c.execute("SELECT id FROM events")]
    assert len(ids) == 5
    with TestClient(create_app(db)) as client:
        assert client.get("/health").status_code == 200
        for event_id in ids:
            response = client.get(f"/events/{event_id}")
            assert response.status_code == 200
            card = response.json()
            assert card == db.load_event(event_id)
            assert datetime.fromisoformat(card["published_at"]).utcoffset() == timedelta(hours=9)
            assert not {"revision", "changed_at", "verification_reason", "index_state"} & card.keys()
        assert len(client.get("/events/gdp").json()["updates"]) == 2
        assert client.get("/events/fed").json()["related"][0]["publisher"] == "CNBC"
    assert state(db) == before


def test_hidden_event_still_accessible_by_id(db):
    with db.transaction(write=True) as c:
        c.execute("UPDATE events SET importance=2 WHERE id='gdp'")
    with TestClient(create_app(db)) as client:
        r = client.get("/events/gdp")
        assert r.status_code == 200
        assert r.json()["place"] == "hidden"
        assert r.json()["major"] is False


def test_search_failure_and_recovery_do_not_break_general_news(db):
    calls = []

    def probe():
        calls.append(True)
        if len(calls) == 1:
            raise TimeoutError(PRIVATE)
        return len(calls) > 2

    with TestClient(create_app(db, filing_probe=probe)) as client:
        for expected in ("unavailable", "unavailable", "ready"):
            health = client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "ok", "mode": "demo", "filing_search": expected}
            assert client.get("/events/gdp").json() == db.load_event("gdp")
    assert len(calls) == 3


def test_database_failure_returns_503(db):
    with db.transaction(write=True) as c:
        c.execute("ALTER TABLE events RENAME TO missing_events")
    with TestClient(create_app(db)) as client:
        for path in ("/health", "/events/gdp"):
            r = client.get(path)
            assert r.status_code == 503
            assert r.json() == {"detail": "뉴스를 불러올 수 없어요. 잠시 후 다시 시도해 주세요."}


@pytest.mark.parametrize("failure, status", [(sqlite3.OperationalError, 503), (RuntimeError, 500)])
def test_errors_never_return_internal_details(db, monkeypatch, failure, status):
    def fail(*args):
        raise failure(PRIVATE)

    monkeypatch.setattr(db, "load_event", fail)
    monkeypatch.setattr(db, "check_feed", fail)
    with TestClient(create_app(db), raise_server_exceptions=False) as client:
        for path in ("/health", "/events/gdp"):
            response = client.get(path)
            assert response.status_code == status
            assert set(response.json()) == {"detail"}
            for token in ("fake-key", "private", "sqlite3", "Traceback", str(db.path)):
                assert token not in response.json()["detail"]


def test_response_filters_unknown_fields(db, monkeypatch):
    data = db.load_event("gdp")
    data["internal"] = PRIVATE
    data["updates"][0]["internal"] = PRIVATE
    monkeypatch.setattr(db, "load_event", lambda _: data)
    with TestClient(create_app(db)) as client:
        r = client.get("/events/gdp")
        assert r.status_code == 200 and "fake-key" not in r.text


def test_local_vite_origins_only(db):
    with TestClient(create_app(db)) as client:
        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            r = client.get("/events/gdp", headers={"Origin": origin})
            assert r.headers["access-control-allow-origin"] == origin
        r = client.get("/events/gdp", headers={"Origin": "https://example.org"})
        assert "access-control-allow-origin" not in r.headers
