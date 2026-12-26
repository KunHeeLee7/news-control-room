"""Exercise the public company and briefing contracts with isolated SQLite snapshots."""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import AT, KEY, counts, make_db, publish, register

from app import match_store, snapshots
from app.db import Database
from app.main import create_app
from app.match_store import store_match
from app.matches import EvidencePair, MatchResult


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


@pytest.fixture
def client(db):
    with TestClient(create_app(db)) as api:
        yield api


def save_result(db, key=KEY, relation="indirect", doc="report", version=1, parts=("risk-01",)):
    event_id, revision, company_id = key
    with db.transaction() as c:
        aid = c.execute(
            "SELECT article_id FROM event_versions WHERE event_id=? AND revision=?", key[:2]
        ).fetchone()[0]
    pairs = (
        ()
        if relation == "unrelated"
        else tuple(
            EvidencePair(article_id=aid, document_id=doc, document_version=version, part_id=part)
            for part in parts
        )
    )
    store_match(
        db,
        MatchResult(
            event_id=event_id,
            revision=revision,
            company_id=company_id,
            state="done",
            relation=relation,
            reason_ko=f"시험 기업 {company_id} 연결 이유",
            unknown_ko="추가 확인 필요",
            evidence_pairs=pairs,
        ),
    )


def get(client, query="CHIP"):
    r = client.get("/briefings", params={"tickers": query})
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    data = r.json()
    assert set(data) == {"checked_at", "items", "analysis_status"}
    assert datetime.fromisoformat(data["checked_at"]).utcoffset() == timedelta(hours=9)
    return data


def test_directory_only_public_fields_even_without_filing(db, client):
    with db.transaction(True) as c:
        c.execute("INSERT INTO companies VALUES ('apple','AAPL','애플','Apple','[]')")
    r = client.get("/companies")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json() == [{"ticker": "AAPL", "name_ko": "애플"}, {"ticker": "CHIP", "name_ko": "반도체"}]
    assert get(client, "aapl")["analysis_status"] == "partial"
    assert (
        client.get("/companies", headers={"Origin": "http://localhost:5173"}).headers[
            "access-control-allow-origin"
        ]
        == "http://localhost:5173"
    )


@pytest.mark.parametrize("query", ["", "?tickers=", "?tickers=%20", "?tickers=,&tickers="])
def test_no_selection_is_empty_even_when_matching(db, client, query):
    save_result(db)
    data = client.get("/briefings" + query).json()
    assert data["analysis_status"] == "ready" and data["items"] == []


@pytest.mark.parametrize(
    "selection", ["NOTFOUND", "CHIP,NOPE", ["NOPE", "CHIP"], "ß", "CHIP' OR 1=1 --"]
)
def test_unknown_ticker_rejects_entire_request(client, selection):
    r = client.get("/briefings", params={"tickers": selection})
    assert r.status_code == 422
    assert r.json() == {
        "detail": [
            {"loc": ["query", "tickers"], "msg": "지원하지 않는 티커예요.", "type": "value_error"}
        ]
    }


def test_two_companies_single_hidden_card_order_and_deduplication(db, client):
    register(db, "cars", "auto")
    save_result(db, parts=("risk-01", "business-01"))
    save_result(db, ("rule", 1, "cars"), "direct", "auto")
    general = client.get("/events").json()
    assert not any(general[k] for k in ("fresh", "past", "major"))
    assert client.get("/events/rule").json()["importance"] == 2
    data = get(client, [" chip,CHIP, cars", "CARS", "chip"])
    assert data["analysis_status"] == "ready"
    (card,) = data["items"]
    assert set(card) == {"event_id", "revision", "title_ko", "matches"}
    assert (card["event_id"], card["revision"]) == ("rule", 1)
    chip, cars = card["matches"]
    assert [m["ticker"] for m in card["matches"]] == ["CHIP", "CARS"]
    assert [m["relation"] for m in card["matches"]] == ["indirect", "direct"]
    assert chip["reason_ko"] == "시험 기업 chip 연결 이유"
    assert cars["reason_ko"] == "시험 기업 cars 연결 이유"
    assert chip["unknown_ko"] == "추가 확인 필요"
    assert set(chip) == {"ticker", "relation", "reason_ko", "unknown_ko", "evidence"}
    article, filing = chip["evidence"]
    assert article == {
        "kind": "event",
        "article_id": 1,
        "published_on": "2023-10-17",
        "section": "원문",
        "url": "https://example.org/article/1",
        "label": "BIS · Export rule",
    }
    assert filing == {
        "kind": "filing",
        "document_id": "report",
        "document_version": 1,
        "part_id": "business-01",
        "label": "CHIP · Item 1",
        "published_on": "2023-02-24",
        "section": "Item 1",
        "url": "https://example.org/report/1",
    }
    assert cars["evidence"][1]["document_id"] == "auto"
    assert get(client, "CARS,CHIP")["items"][0]["matches"] == [cars, chip]
    assert get(client, "cars")["items"][0]["matches"] == [cars]
    assert counts(db) == (2, 3)


@pytest.mark.parametrize(
    ("state", "expected"), [("pending", "partial"), ("held", "partial"), ("failed", "unavailable")]
)
def test_incomplete_status_and_mixed_results(db, client, state, expected):
    register(db, "cars", "auto")
    save_result(db)
    with db.transaction(True) as c:
        c.execute(
            "INSERT INTO event_companies(event_id,revision,company_id,state) VALUES ('rule',1,'cars',?)",
            (state,),
        )
    missing = get(client, "CARS")
    assert missing["analysis_status"] == expected and not missing["items"]
    mixed = get(client, "CHIP,CARS")
    assert mixed["analysis_status"] == "partial" and mixed["items"] == get(client)["items"]
    assert get(client)["analysis_status"] == "ready"


def test_no_events_or_unrelated_is_ready(db, client, tmp_path):
    clean = Database(tmp_path / "empty.sqlite3")
    with TestClient(create_app(clean)) as other:
        assert other.get("/companies").json() == []
        register(clean)
        assert get(other)["analysis_status"] == "ready"
    save_result(db, relation="unrelated")
    data = get(client)
    assert data["analysis_status"] == "ready" and data["items"] == []


def test_latest_revision_only_and_recent_change_order(db, client):
    save_result(db)
    publish(db, 2, event_id="second")
    save_result(db, ("second", 1, "chip"))
    assert [c["event_id"] for c in get(client)["items"]] == ["second", "rule"]
    publish(db, 3, "update")
    data = get(client)
    assert data["analysis_status"] == "partial"
    assert [c["event_id"] for c in data["items"]] == ["second"]
    save_result(db, ("rule", 2, "chip"))
    data = get(client)
    assert data["analysis_status"] == "ready"
    assert [(c["event_id"], c["revision"]) for c in data["items"]] == [("rule", 2), ("second", 1)]
    assert data["items"][0]["matches"][0]["evidence"][0]["article_id"] == 3


def test_stale_correction_does_not_leak(db, client):
    save_result(db)
    register(db, version=2, when=AT)
    data = get(client)
    assert data["analysis_status"] == "partial" and data["items"] == []


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE match_evidence SET part_id='risk-999' WHERE part_id='risk-01'",
        "UPDATE articles SET url='javascript:private'",
        "UPDATE event_companies SET reason_ko='비밀 https://secret.test'",
        "DELETE FROM match_evidence",
    ],
)
def test_bad_evidence_hides_whole_match(db, client, sql):
    save_result(db, parts=("risk-01", "business-01"))
    with db.transaction(True) as c:
        c.execute(sql)
    data = get(client)
    assert data["analysis_status"] == "partial" and data["items"] == []


def test_missing_snapshot_isolated_from_other_company_and_general_feed(db, client):
    save_result(db)
    path = register(db, "cars", "auto")
    save_result(db, ("rule", 1, "cars"), "direct", "auto")
    path.unlink()
    assert get(client, "CARS")["analysis_status"] == "unavailable"
    mixed = get(client, "CHIP,CARS")
    assert mixed["analysis_status"] == "partial" and mixed["items"] == get(client)["items"]
    assert client.get("/events").status_code == 200


def test_no_inference_no_cursor_write_and_file_cache_only_per_request(db, monkeypatch):
    publish(db, 2, event_id="second")
    save_result(db)
    save_result(db, ("second", 1, "chip"))

    def snapshot():
        with db.transaction() as c:
            return list(c.iterdump())

    before = snapshot()
    probe = Mock(side_effect=AssertionError("Unexpected search"))
    monkeypatch.setattr("app.match_jobs.judge", probe)
    reader = Mock(wraps=match_store.read_version)
    monkeypatch.setattr(match_store, "read_version", reader)
    with TestClient(create_app(db, filing_probe=probe)) as client:
        assert len(get(client)["items"]) == 2
        assert len(get(client)["items"]) == 2
    assert reader.call_count == 2
    assert snapshot() == before
    probe.assert_not_called()


@pytest.mark.parametrize("path", ["/companies", "/briefings?tickers=CHIP"])
def test_unavailable_database_is_sanitized(db, client, path):
    with db.transaction(True) as c:
        c.execute("ALTER TABLE companies RENAME TO private_data")
    r = client.get(path)
    assert r.status_code == 503 and set(r.json()) == {"detail"}
    assert "private_data" not in r.text and "sqlite" not in r.text
    assert client.get("/events").status_code == 200


def test_legacy_db_keeps_general_feed_and_does_not_migrate(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as c:
        c.executescript(snapshots.V1_SQL.read_text(encoding="utf-8"))
    old = Database(path)
    with TestClient(create_app(old)) as client:
        assert client.get("/companies").status_code == 503
        assert client.get("/briefings?tickers=CHIP").status_code == 503
        assert client.get("/events").status_code == 200
    with old.transaction() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 1


def test_docs_describe_reads_only_and_vite_can_fetch_them(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/companies", "/briefings"):
        assert set(paths[path]) == {"get"}
        assert client.post(path).status_code == 405
        assert (
            client.get(path, headers={"Origin": "http://127.0.0.1:5173"}).headers[
                "access-control-allow-origin"
            ]
            == "http://127.0.0.1:5173"
        )
    assert paths["/briefings"]["get"]["parameters"][0]["required"] is False


def test_corrected_document_restores_latest_card(db, client):
    from app.company_knowledge import load_version
    from app.demo_matches import fixed_reply
    from app.match_jobs import ensure_match

    save_result(db)
    register(db, version=2, when=AT)
    assert get(client)["items"] == []
    ensure_match(
        db,
        *KEY,
        lookup=lambda **_: load_version(db, 2, company_id="chip", document_id="report"),
        generate=fixed_reply,
    )
    data = get(client)
    assert data["analysis_status"] == "ready"
    proof = data["items"][0]["matches"][0]["evidence"][1]
    assert proof["document_version"] == 2 and proof["url"].endswith("/report/2")
