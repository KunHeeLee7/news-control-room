import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest

from app.db import Database, StaleWork, stamp, time_of
from app.rules import score
from app.seed_demo import seed
from app.vectors import VectorStore, default_folder

T = time_of("2026-12-24T03:00:00Z")
CARD = {
    "title_ko": "3분기 성장률",
    "summary_ko": "전분기보다 높아요",
    "key_label": "GDP",
    "key_value": "4.3%",
    "why_ko": "실질 생산",
    "good_ko": "성장",
    "worry_ko": "변동",
    "importance": 4,
    "importance_reason": "전체 경제",
}


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "a.sqlite3")
    d.source("Fed", "official", "https://example.org/feed", 1)
    d.source("GKG", "news", "https://example.org/gkg", 15)
    return d


def input_row(i, when=T, body=None):
    return {
        "title": str(i),
        "publisher": "P" + str(i),
        "url": f"https://example.org/{i}",
        "published_at": when,
        "body": body,
    }


def one(db, sql):
    with db.transaction() as c:
        return c.execute(sql).fetchone()[0]


def publish(db, i, action="create", kind=1, when=T, now=T, body="a" * 700, **changes):
    db.save_batch(kind, [input_row(i, when, body if kind == 1 else None)], now=now)
    job = db.claim_next(now)
    decision = {
        "action": action,
        "relation": {"create": "신규", "attach": "중복", "update": "후속", "promote": "중복"}[action],
        "target_event_id": None if action == "create" else "gdp",
        "card": CARD | changes,
    }
    return db.apply_result(
        job["article_id"], job["tries"], decision, now, new_id="gdp" if i == 1 else str(i)
    )


def test_reopen_backup_and_foreign_db(db, tmp_path):
    publish(db, 1)
    assert Database(db.path).load_event("gdp", T)["key_value"] == "4.3%"
    backup = tmp_path / "copy.sqlite3"
    db.backup(backup)
    assert one(Database(backup), "PRAGMA integrity_check") == "ok"
    with pytest.raises(FileExistsError):
        db.backup(backup)
    other = tmp_path / "other.sqlite3"
    c = sqlite3.connect(other)
    c.execute("CREATE TABLE test(x)")
    c.close()
    with pytest.raises(ValueError):
        Database(other)


def test_demo(tmp_path):
    path = tmp_path / "sample.sqlite3"
    seed(path, T)
    demo = seed(path, T)
    data = demo.load_lists(T)
    assert [len(data[k]) for k in ("fresh", "past", "major")] == [2, 3, 3]
    assert len(demo.load_event("gdp", T)["updates"]) == 2
    assert "Fox Business" not in str(data)
    assert one(demo, "SELECT count(*) FROM events") == 5
    with pytest.raises(ValueError):
        Database(path)


def test_batch_cursor(db):
    item = input_row(1, body="a" * 9500 + "last")
    db.save_batch(1, [item, item], "a", now=T)
    changed = db.save_batch(1, [item | {"body": "replacement"}], "b", now=T)
    assert changed == {"new": [], "changed": [item["url"]]}
    with pytest.raises(ValueError):
        db.save_batch(1, [input_row(2), input_row(3) | {"url": "file:///wrong"}], "c")
    assert one(db, "SELECT cursor_value FROM sources WHERE id=1") == "b"
    assert one(db, "SELECT count(*) FROM articles") == 1
    assert db.claim_next(T)["body"].endswith("last")
    db.source_error(1, "timeout")
    assert db.load_lists(T)["sources"][0] == {
        "name": "Fed",
        "ok": False,
        "last_success_at": "2026-12-24T12:00:00+09:00",
    }


def test_news_body(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.save_batch(2, [input_row(1, body="not allowed")])


def test_worker_race_and_recovery(db):
    db.save_batch(1, [input_row(1)])
    with ThreadPoolExecutor(2) as pool:
        jobs = list(pool.map(lambda _: db.claim_next(T, 30), range(2)))
    assert jobs.count(None) == 1
    late = T + timedelta(seconds=31)
    assert Database(db.path).claim_next(late)["tries"] == 2
    with pytest.raises(StaleWork):
        db.mark_failure(1, 1, "old", now=late)
    assert db.mark_failure(1, 2, "timeout", late + timedelta(seconds=2), now=late) == "pending"
    assert db.claim_next(late) is None
    assert db.claim_next(late + timedelta(seconds=2))["tries"] == 3
    assert db.mark_failure(1, 3, "timeout", late, now=late + timedelta(seconds=3)) == "failed"


def test_scenario(db):
    publish(db, 1)
    publish(db, 2, "attach", 2)
    publish(db, 3, "attach", 2)
    rev = publish(db, 4, "update", key_value="4.4%")
    attached = publish(db, 5, "update", body="see attachment")
    assert attached["action"] == "attach" and rev["changed_at"] == attached["changed_at"]
    assert [
        one(db, "SELECT count(*) FROM " + table)
        for table in ("articles", "events", "event_updates", "event_versions")
    ] == [5, 1, 3, 2]
    ev = db.load_event("gdp", T)
    assert ev["key_value"] == "4.4%" and ev["status"] == "후속"
    assert len(ev["related"]) == 2
    assert db.resolve_evidence(1, "other") is None
    assert db.resolve_evidence(1, "gdp")["url"] == "https://example.org/1"


def test_backup_preserves_follow_up_history(db, tmp_path):
    publish(db, 1)
    publish(db, 2, "update", key_value="4.4%")
    backup = tmp_path / "before.sqlite3"
    db.backup(backup)
    publish(db, 3, "update", key_value="4.5%")
    restored = Database.restore(backup, tmp_path / "restored.sqlite3")
    assert restored.load_event("gdp", T)["key_value"] == "4.4%"
    assert db.load_event("gdp", T)["key_value"] == "4.5%"
    with restored.transaction() as c:
        assert tuple(c.execute("SELECT id, revision FROM events").fetchone()) == ("gdp", 2)
        rows = c.execute("SELECT event_id, revision FROM event_versions ORDER BY revision")
        assert [tuple(row) for row in rows] == [("gdp", 1), ("gdp", 2)]


def test_promote_and_cursor(db):
    publish(db, 1, kind=2)
    lists = db.load_lists(T)
    assert not lists["major"] and lists["fresh"][0]["reliability"] == 0.2
    publish(db, 2, "promote")
    delta = db.changes_since(lists["checked_at"], T)
    assert [e["id"] for e in delta["events"] if e["major"]] == ["gdp"]
    publish(db, 3, "attach", 2)
    assert db.changes_since(delta["checked_at"], T)["events"] == []
    assert one(db, "SELECT revision FROM events") == 2


def test_late_official_release(db):
    # News first: the release has an earlier time but must still take over the card.
    publish(db, 1, kind=2)
    early = T - timedelta(minutes=30)
    result = publish(db, 2, "update", when=early, key_value="4.4%")
    assert result["action"] == "promote"
    event = db.load_event("gdp", T)
    assert (event["key_value"], event["reliability"], event["major"]) == ("4.4%", 1.0, True)
    # Official card: an even older release only adds its link.
    result = publish(db, 3, "update", when=early - timedelta(days=1), key_value="4.0%")
    assert result["action"] == "attach"
    event = db.load_event("gdp", T)
    assert event["key_value"] == "4.4%" and len(event["updates"]) == 2


def test_labels(db):
    publish(db, 1)
    publish(db, 2, "attach", 2)
    label = "12월 24일 12:00 발표"
    assert db.load_event("gdp", T)["updates"][0]["label"] == label
    assert db.resolve_evidence(1, "gdp") == {
        "source": "Fed",
        "label": label,
        "url": "https://example.org/1",
    }
    assert db.resolve_evidence(2, "gdp")["source"] == "P2"
    assert db.resolve_evidence(2, "gdp")["label"] == "2"


def test_demo_matches_screen(tmp_path):
    demo = seed(tmp_path / "sample.sqlite3", T)
    before = demo.load_lists(T)
    demo.refresh_scores(T)
    assert [e["buzz"] for e in demo.load_lists(T)["fresh"]] == [e["buzz"] for e in before["fresh"]]
    assert demo.load_event("fed", T)["related"][0]["publisher"] == "CNBC"
    assert demo.load_event("gdp", T)["updates"][0]["label"].endswith(" · 3차 발표")


def test_chroma_folder(tmp_path):
    ascii_db = Path("C:/repo/news.sqlite3")
    assert default_folder(ascii_db) == Path("C:/repo/news.chroma")
    if os.name == "nt":
        first = default_folder(Path("C:/한글/news.sqlite3"))
        assert str(first).isascii() and first != default_folder(Path("C:/한글/demo.sqlite3"))
        with pytest.raises(ValueError):
            VectorStore(Database(tmp_path / "a.sqlite3"), tmp_path / "한글")


def test_rollback_and_reject_invalid_article(db):
    publish(db, 1)
    with pytest.raises(sqlite3.IntegrityError):
        publish(db, 2, "update", importance=7)
    assert one(db, "SELECT revision FROM events") == 1
    assert one(db, "SELECT count(*) FROM event_updates") == 1
    assert db.mark_failure(2, 1, "validation", now=T) == "failed"
    with pytest.raises(ValueError):
        publish(db, 3, "update", kind=2)


def test_lists_keep_every_past_card_in_order(db):
    for i in range(1, 61):
        publish(db, i, when=T - timedelta(hours=23 + i))
    publish(db, 61, importance=1)
    data = db.load_lists(T)
    assert not data["fresh"] and len(data["major"]) == len(data["past"]) == 60
    times = [e["published_at"] for e in data["past"]]
    assert times == sorted(times, reverse=True)
    assert data["past"][0]["id"] == "gdp"
    assert db.load_event("61", T)["place"] == "hidden"
    assert db.load_event("missing") is None


def test_buzz():
    items = [
        {
            "source_kind": "news",
            "title": str(i),
            "origin_key": None,
            "title_key": None,
            "published_at": stamp(T - timedelta(hours=h)),
        }
        for i, h in enumerate([1, 2, 3, 4, 7, 8, 13, 14])
    ]
    assert score(items + items, T)[:2] == (0.8, 0.9)


def test_quota(db):
    def reserve(_):
        return db.reserve_call(
            "shared", T, T + timedelta(days=1), 1, {"model": "fake", "task": "test"}, now=T
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(reserve, range(2)))
    assert results.count(None) == 1
    db.finish_call(next(filter(None, results)), "error", 12)
    assert reserve(None) is None


def test_chroma(db):
    publish(db, 1)
    vs = VectorStore(db)
    jobs = db.pending_index()
    for job in jobs:
        vs.write(job, [job["document"]], [[1.0, 0.0]])
    assert len(vs.search([1.0, 0.0], event_id="gdp", since=T)) == 2
    assert not vs.search([1.0, 0.0], event_id="wrong")
    assert not vs.search([1.0, 0.0], until=T)
    old = next(j for j in jobs if j["kind"] == "card")
    publish(db, 2, "update", title_ko="수정")
    assert vs.search([1.0, 0.0], kind="card") == []
    assert not vs.write(old, ["stale"], [[1.0, 0.0]])
    new = next(j for j in db.pending_index() if j["kind"] == "card")
    with pytest.raises(ValueError):
        vs.write(new, [], [])
    assert one(db, "SELECT index_state FROM events") == "failed"
    vs.write(new, ["수정"], [[0.0, 1.0]])
    assert vs.search([0.0, 1.0], kind="card")[0]["document"] == "수정"
    assert vs.collection.count() == 2
    vs.client.close()


def test_review(db):
    publish(db, 1)
    db.review("gdp", "conflict", "검토 필요", 0.5)
    publish(db, 2, "attach", 2)
    db.refresh_scores(T)
    assert not db.load_lists(T)["major"]
    db.clear_review("gdp", T)
    assert db.load_event("gdp", T)["major"]


def test_tomorrow(tmp_path):
    path = tmp_path / "demo.sqlite3"
    seed(path, T)
    later = T + timedelta(days=2)
    data = seed(path, later).load_lists(later)
    assert len(data["fresh"]) == 2 and len(data["past"]) == 3


def test_stale_work_after_restart(db):
    db.save_batch(1, [input_row(1)])
    for i in range(3):
        assert db.claim_next(T + timedelta(seconds=i), 1)["tries"] == i + 1
    assert db.claim_next(T + timedelta(seconds=3)) is None
    assert one(db, "SELECT state FROM articles") == "failed"


def test_reindex(db):
    publish(db, 1)
    for job in db.pending_index():
        db.finish_index(job)
    assert not db.pending_index()
    db.requeue_index()
    assert len(db.pending_index()) == 2


def test_time_validation(db):
    with pytest.raises(ValueError):
        db.save_batch(1, [input_row(1, "2026-12-24T12:00:00")])
    with pytest.raises(ValueError):
        db.save_batch(1, [input_row(1, None)])
    with pytest.raises(ValueError):
        db.changes_since(None, T)
