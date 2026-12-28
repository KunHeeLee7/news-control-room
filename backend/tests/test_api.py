"""Exercise only temporary SQLite files. No external search, network or model is required."""

import sqlite3
import sys
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import Database, stamp, time_of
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


def test_versioned_detail_is_opt_in_and_matches_the_current_body(db):
    with TestClient(create_app(db)) as client:
        path = "/events/gdp"
        original = client.get(path).json()
        assert "revision" not in original
        assert client.get(path + "?include_revision=false").json() == original
        with db.transaction() as c:
            rev = c.execute("SELECT revision FROM events WHERE id='gdp'").fetchone()[0]
        current = path + "?include_revision=true"
        assert client.get(current).json() == {**original, "revision": rev}
        with db.transaction(write=True) as c:
            c.execute("UPDATE events SET revision=revision+1, summary_ko='새 설명' WHERE id='gdp'")
        assert client.get(current).json() == {**original, "revision": rev + 1, "summary_ko": "새 설명"}
        assert client.get("/events/missing?include_revision=true").status_code == 404
        assert client.get(path + "?include_revision=bad").status_code == 422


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
            feed = client.get("/events").json()
            assert len(feed["fresh"]) == 2
            assert poll(client, feed["checked_at"])["events"] == []
    assert len(calls) == 3


def test_database_failure_returns_503(db):
    with db.transaction(write=True) as c:
        c.execute("ALTER TABLE events RENAME TO missing_events")
    with TestClient(create_app(db)) as client:
        for path in ("/health", "/events/gdp", "/events", "/events/new?since=2025-01-01T00:00:00Z"):
            r = client.get(path)
            assert r.status_code == 503
            assert r.json() == {"detail": "뉴스를 불러올 수 없어요. 잠시 후 다시 시도해 주세요."}


@pytest.mark.parametrize("failure, status", [(sqlite3.OperationalError, 503), (RuntimeError, 500)])
def test_errors_never_return_internal_details(db, monkeypatch, failure, status):
    def fail(*args):
        raise failure(PRIVATE)

    monkeypatch.setattr(db, "load_event", fail)
    monkeypatch.setattr(db, "check_feed", fail)
    monkeypatch.setattr(db, "load_lists", fail)
    monkeypatch.setattr(db, "changes_since", fail)
    with TestClient(create_app(db), raise_server_exceptions=False) as client:
        for path in ("/health", "/events/gdp", "/events", "/events/new?since=2025-01-01T00:00:00Z"):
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


def ids(cards):
    return [card["id"] for card in cards]


def poll(client, since):
    response = client.get("/events/new", params={"since": since})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert set(payload) == {"checked_at", "events"}
    return payload


def test_demo_lists_and_static_new_route(db):
    with TestClient(create_app(db)) as client:
        response = client.get("/events")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        feed = response.json()
        assert set(feed) == {"fresh", "past", "major", "sources", "checked_at"}
        assert ids(feed["fresh"]) == ["pce", "gdp"]
        assert ids(feed["past"]) == ["coal", "bank", "fed"]
        assert set(ids(feed["major"])) == {"pce", "gdp", "fed"}
        assert len(feed["sources"]) == 11
        for item in feed["fresh"] + feed["past"]:
            assert item == client.get("/events/" + item["id"]).json()
        assert feed["checked_at"].endswith("+09:00")
        assert poll(client, feed["checked_at"])["events"] == []
        assert client.get("/events/new").status_code == 422
        assert client.get("/events/missing").status_code == 404
        assert client.get("/events/gdp").status_code == 200
        paths = client.get("/openapi.json").json()["paths"]
        assert paths["/events/new"]["get"]["parameters"][0]["required"]


def test_empty_lists_and_source_status(tmp_path):
    db = Database(tmp_path / "empty.sqlite3")
    source = db.source("BEA", "official", "https://example.org/feed", 1)
    db.source_error(source, PRIVATE)
    with TestClient(create_app(db)) as client:
        data = client.get("/events").json()
        assert data["fresh"] == data["past"] == data["major"] == []
        assert data["sources"] == [{"name": "BEA", "ok": False, "last_success_at": None}]
        assert poll(client, data["checked_at"])["events"] == []


@pytest.mark.parametrize("path", ["/events", "/events/new"])
def test_exact_24_hour_cutoff_and_visibility(tmp_path, monkeypatch, path):
    now = time_of("2026-12-26T12:00:00+09:00")
    db = seed(tmp_path / "edge.sqlite3", now - timedelta(minutes=1))
    monkeypatch.setattr("app.db.time_of", lambda value=None: now if value is None else time_of(value))
    boundary = now - timedelta(hours=24)
    with db.transaction(write=True) as c:
        c.execute("UPDATE events SET published_at=? WHERE id='gdp'", (stamp(boundary),))
        c.execute(
            "UPDATE events SET published_at=? WHERE id='pce'",
            (stamp(boundary + timedelta(microseconds=1)),),
        )
        c.execute("UPDATE events SET importance=2, published_at=? WHERE id='coal'", (stamp(now),))
        c.execute("UPDATE events SET verification='conflict' WHERE id='fed'")
    with TestClient(create_app(db)) as client:
        if path == "/events/new":
            changes = poll(client, stamp(now - timedelta(minutes=2)))
            assert time_of(changes["checked_at"]) == now
            assert ids(changes["events"]) == ["pce"]
            return
        feed = client.get("/events").json()
        assert time_of(feed["checked_at"]) == now
        assert ids(feed["fresh"]) == ["pce"]
        assert feed["past"][0]["id"] == "gdp" and feed["past"][0]["place"] == "past"
        assert "coal" not in ids(feed["past"])
        assert "fed" not in ids(feed["major"])


def test_delayed_publication_retry_and_followup(tmp_path, monkeypatch):
    now = time_of("2026-12-26T12:00:00.123456+09:00")
    monkeypatch.setattr("app.db.time_of", lambda value=None: now if value is None else time_of(value))
    db = Database(tmp_path / "poll.sqlite3")
    official = db.source("BEA", "official", "https://example.org/feed", 1)
    news = db.source("News", "news", "https://example.org/news", 15)

    def publish(seq, action, value):
        duplicate = action == "attach"
        article = {
            "title": "GDP",
            "publisher": "Example",
            "url": f"https://example.org/{seq}",
            "published_at": now - timedelta(hours=1, minutes=10 - seq),
            "body": None if duplicate else "x" * 600,
        }
        db.save_batch(news if duplicate else official, [article])
        job = db.claim_next()
        decision = {
            "action": action,
            "relation": {"create": "신규", "attach": "중복", "update": "후속"}[action],
            "target_event_id": None if action == "create" else "gdp",
            "card": {
                "title_ko": "GDP",
                "summary_ko": "발표",
                "key_label": "GDP",
                "key_value": value,
                "why_ko": "경제",
                "good_ko": "성장",
                "worry_ko": "변동",
                "importance": 4,
                "importance_reason": "경제 지표",
            },
        }
        return db.apply_result(job["article_id"], job["tries"], decision, new_id="gdp")

    with TestClient(create_app(db)) as client:
        first = client.get("/events").json()["checked_at"]
        assert first == "2026-12-26T12:00:00.123456+09:00"
        created = publish(1, "create", "4.3%")
        changes = poll(client, first)
        assert ids(changes["events"]) == ["gdp"]
        assert time_of(changes["events"][0]["published_at"]) < time_of(first)
        # The same cursor is safe for retries or a second reader. Advance only after success.
        assert ids(poll(client, stamp(first))["events"]) == ["gdp"]
        assert not poll(client, created["changed_at"])["events"]
        publish(2, "attach", "ignored")
        quiet = poll(client, changes["checked_at"])
        assert quiet["events"] == []
        publish(3, "update", "4.4%")
        publish(4, "update", "4.5%")
        next_page = poll(client, quiet["checked_at"])
        assert ids(next_page["events"]) == ["gdp"]
        assert next_page["events"][0]["key_value"] == "4.5%"
        assert not poll(client, next_page["checked_at"])["events"]


@pytest.mark.parametrize(
    "since",
    [
        "",
        "not-a-date",
        "2026-12-24",
        "2026-12-24T00:00:00",
        "2026-02-30T12:00:00Z",
        "2026-12-24T00:00:00+09:60",
        "2026-12-24T24:00:00Z",
        "9999-12-31T23:59:59Z",
        "0001-01-01T00:00:00+14:00",
        "2026-12-24T00:00:00.1234567Z",
        "fake-key-1234",
    ],
)
def test_invalid_since_returns_422_without_moving_cursor(tmp_path, since):
    db = Database(tmp_path / "live.db")
    before = state(db)
    with TestClient(create_app(db)) as client:
        r = client.get("/events/new", params={"since": since})
        assert r.status_code == 422
        assert "detail" in r.json() and "fake-key" not in r.text
    assert state(db) == before


def test_unescaped_plus_and_duplicate_since(db):
    with TestClient(create_app(db)) as client:
        since = client.get("/events").json()["checked_at"]
        assert client.get("/events/new?since=" + since).status_code == 422
        assert client.get("/events/new", params=[("since", since), ("since", since)]).status_code == 422
        assert not poll(client, since)["events"]
