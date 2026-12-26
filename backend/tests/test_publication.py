"""Check the release boundary with a controlled UTC clock and no waiting."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from match_cases import register
from test_briefings import save_result
from test_db import CARD, input_row

from app.db import Database, StaleWork, stamp, time_of
from app.main import create_app

RELEASE = "2026-12-28T09:00:00.123456+09:00"
AT = time_of(RELEASE)
BEFORE = AT - timedelta(microseconds=1)
DECISION = {"action": "create", "relation": "신규", "card": CARD | {"importance": 5}}


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "release.sqlite3", demo=True)
    register(db)
    db.source("BIS", "official", "https://example.org/feed", 1)
    db.source("News", "news", "https://example.org/news", 15)
    return db


def stage(db):
    item = input_row(1, RELEASE, "policy " * 100)
    start = AT - timedelta(days=2)
    db.save_batch(1, [item], now=start)
    assert db.save_batch(1, [item], now=BEFORE) == {"new": [], "changed": []}


def finish(db, job):
    db.apply_result(job["article_id"], job["tries"], DECISION, AT, new_id="rule")
    save_result(db)


def test_queue_preserves_input_and_releases_once_after_reopen(db):
    stage(db)
    assert db.claim_next(AT - timedelta(days=2)) is None
    assert db.claim_next(BEFORE) is None
    with db.transaction() as c:
        row = c.execute("SELECT state,tries,published_at,body_text FROM articles").fetchone()
        assert tuple(row) == ("pending", 0, stamp(AT), "policy " * 100)
    db = Database(db.path, demo=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [x for x in pool.map(db.claim_next, (AT, RELEASE)) if x]
    assert len(jobs) == 1 and jobs[0]["tries"] == 1
    finish(db, jobs[0])
    assert db.claim_next(AT + timedelta(seconds=1)) is None


def test_waiting_article_does_not_block_due_news_or_early_retry(db):
    stage(db)
    now = AT - timedelta(hours=2)
    db.save_batch(2, [input_row(2, now)], now=now)
    job = db.claim_next(now)
    assert job["title"] == "2"
    retry = now + timedelta(minutes=1)
    db.mark_failure(job["article_id"], 1, "timeout", retry, now=now)
    assert db.claim_next(now) is None
    assert db.claim_next(retry)["tries"] == 2


def test_existing_expired_lease_cannot_bypass_release(db):
    stage(db)
    with db.transaction(write=True) as c:
        c.execute("UPDATE articles SET state='processing',tries=1,lease_until=?", (stamp(BEFORE),))
    assert db.claim_next(BEFORE) is None
    assert db.claim_next(AT)["tries"] == 2


def test_clock_rollback_before_commit(db):
    stage(db)
    job = db.claim_next(AT)
    with pytest.raises(StaleWork):
        db.apply_result(job["article_id"], 1, DECISION, BEFORE, new_id="rule")
    assert db.load_event("rule", BEFORE) is None
    finish(db, job)


def poll(client, since):
    response = client.get("/events/new", params={"since": since})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("legacy", [False, True])
def test_all_routes_and_incremental_delivery(db, monkeypatch, legacy):
    now = BEFORE
    monkeypatch.setattr("app.db.time_of", lambda value=None: now if value is None else time_of(value))
    stage(db)
    if legacy:
        # Simulate a card the old worker had already published two days too early.
        finish(db, db.claim_next(AT))
        with db.transaction(write=True) as c:
            early = stamp(AT - timedelta(days=2))
            c.execute("UPDATE events SET changed_at=?", (early,))
            c.execute("UPDATE service_state SET watermark=?", (early,))
    question = {"question": "성장률 발표와 어떤 관련이 있어?"}
    detail = dict(question, event_id="rule")
    company = dict(detail, ticker="CHIP")
    with TestClient(create_app(db)) as client:
        feed = client.get("/events").json()
        assert not any(feed[k] for k in ("fresh", "past", "major"))
        assert client.get("/events/rule").status_code == 404
        assert db.find_candidates(CARD["title_ko"]) == []
        briefing = client.get("/briefings?tickers=CHIP").json()
        assert briefing["items"] == [] and briefing["analysis_status"] == "ready"
        assert client.post("/ask", json=question).json()["event_ids"] == []
        for body in (detail, company):
            assert client.post("/ask", json=body).status_code == 404
        quiet = poll(client, feed["checked_at"])
        assert quiet["events"] == []
        assert db.claim_next() is None
        now = AT
        if not legacy:
            finish(db, db.claim_next())
        page = poll(client, quiet["checked_at"])
        assert [v["id"] for v in page["events"]] == ["rule"]
        assert poll(client, quiet["checked_at"])["events"] == page["events"]
        assert poll(client, page["checked_at"])["events"] == []
        feed = client.get("/events").json()
        assert [v["id"] for v in feed["fresh"]] == [v["id"] for v in feed["major"]] == ["rule"]
        assert client.get("/events/rule").status_code == 200
        assert db.find_candidates(CARD["title_ko"])[0]["event_id"] == "rule"
        assert client.get("/briefings?tickers=CHIP").json()["items"][0]["event_id"] == "rule"
        assert client.post("/ask", json=question).json()["event_ids"] == ["rule"]
        assert client.post("/ask", json=detail).json()["source"]
        assert len(client.post("/ask", json=company).json()["evidence"]) == 2
        now += timedelta(microseconds=1)
        assert poll(client, page["checked_at"])["events"] == []
        assert db.claim_next() is None


def test_scheduled_followup_keeps_current_revision_until_processed(db):
    stage(db)
    now = AT - timedelta(minutes=1)
    db.save_batch(1, [input_row(2, now, "x" * 650)], now=now)
    current = db.claim_next(now)
    db.apply_result(current["article_id"], 1, DECISION, now, new_id="rule")
    start = db.load_lists(BEFORE)["checked_at"]
    assert db.claim_next(BEFORE) is None
    assert db.load_event("rule", BEFORE)["key_value"] == CARD["key_value"]
    assert db.changes_since(start, AT)["events"] == []
    # Release only makes the job eligible. The worker can finish after a poll.
    job = db.claim_next(AT)
    delayed = AT + timedelta(seconds=30)
    last = db.load_lists(delayed)["checked_at"]
    update = dict(DECISION, action="update", relation="후속", target_event_id="rule")
    update["card"] = dict(CARD, key_value="4.8%")
    result = db.apply_result(job["article_id"], job["tries"], update, delayed)
    assert result["revision"] == 2
    page = db.changes_since(last, delayed)
    assert [(e["id"], e["key_value"]) for e in page["events"]] == [("rule", "4.8%")]
    assert not db.changes_since(page["checked_at"], delayed)["events"]


def test_legacy_future_news_link_does_not_replace_current_source(db, monkeypatch):
    now = BEFORE
    monkeypatch.setattr("app.db.time_of", lambda value=None: now if value is None else time_of(value))
    for i, when in enumerate((BEFORE, AT), 1):
        row = input_row(i, when) | {"publisher": "Wire"}
        db.save_batch(2, [row], now=when)
        job = db.claim_next(when)
        attach = {"action": "attach", "relation": "중복", "target_event_id": "rule"}
        decision = DECISION if i == 1 else attach
        db.apply_result(job["article_id"], 1, decision, when, new_id="rule")
    assert db.resolve_evidence(2, "rule") is None
    assert db.load_event("rule")["related"][0]["url"].endswith("/1")
    now = AT
    assert db.resolve_evidence(2, "rule")["url"].endswith("/2")
    assert db.load_event("rule")["related"][0]["url"].endswith("/2")
