"""Independent F2 cases for the team classifier and the integration worker."""

from datetime import timedelta

import pytest

from app.classify import Label, label_article, match_event
from app.db import Database, time_of
from app.rngd import RngdError

NOW = time_of("2026-12-23T13:30:00Z")
GDP = Label(True, "발표", "GDP", "2026-Q3")
DUP = {"event": 1, "relation": "중복"}
NEW = {"event": 0, "relation": "신규"}
FOLLOW = {"event": 1, "relation": "후속"}
CARD = {
    "title_ko": "미국 성장률 발표",
    "summary_ko": "미국 경제가 성장했습니다.",
    "key_label": "성장률",
    "key_value": "증가",
    "why_ko": "경기를 보여줍니다.",
    "good_ko": "생산 증가",
    "worry_ko": "확인 필요",
    "importance": 3,
    "importance_reason": "경제 전반에 영향을 줍니다.",
}


class Answers:
    def __init__(self, *items):
        self.items = list(items)

    def generate_json(self, *args, **kwargs):
        return self.items.pop(0)


@pytest.fixture
def db(tmp_path):
    store = Database(tmp_path / "events.db")
    store.source("Agency", "official", "https://example.org/agency", 15)
    store.source("Paper", "news", "https://example.org/paper", 15)
    yield store
    with store.transaction() as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def enqueue(db, name, title, when=NOW, source=1, body="Growth increased. " * 40):
    row = {
        "title": title,
        "publisher": "Agency" if source == 1 else "Paper",
        "url": "https://example.org/" + name,
        "published_at": when,
        "body": body if source == 1 else None,
    }
    db.save_batch(source, [row], now=NOW)


@pytest.mark.parametrize("value", [1, -1, False, "0", None])
def test_new_must_not_point_to_a_candidate(db, value):
    seed(db)
    enqueue(db, "new", "GDP update, Q3 2026")
    job = dict(db.claim_next(NOW), country="US", institution="BEA")
    answers = Answers(dict(NEW, event=value), FOLLOW)
    assert match_event(db, answers, job, GDP).action == "update"
    assert not answers.items


@pytest.mark.parametrize("broken", [{"topic": []}, {"period": {}}, {"topic": None}, {"period": 3}])
def test_bad_label_type_requires_correction(broken):
    valid = {"type": "발표", "us_economy": True, "topic": "GDP", "period": "2026-Q3"}
    job = {"published_at": "2026-12-23", "title": "GDP Q3 2026", "body": None, "publisher": "Agency"}
    answers = Answers(valid | broken, valid | broken)
    with pytest.raises(RngdError, match="invalid_generation"):
        label_article(answers, job)
    assert not answers.items


def seed(db, country="US", institution="BEA"):
    enqueue(db, "first", "GDP (Second Estimate), 3rd Quarter 2026", NOW - timedelta(days=28))
    job = db.claim_next(NOW)
    fields = dict(
        CARD,
        indicator="GDP",
        period_key="2026-Q3",
        country=country,
        institution=institution,
        release_stage="second",
    )
    db.apply_result(
        job["article_id"],
        job["tries"],
        {"action": "create", "relation": "신규", "card": fields},
        NOW,
        new_id="growth",
    )


@pytest.mark.parametrize(
    "country, institution, period, expected",
    [
        ("US", "BEA", "2026-Q3", "attach"),
        ("US", "BEA", "2026-Q2", "create"),
        ("GB", "BEA", "2026-Q3", "create"),
        ("US", "Other", "2026-Q3", "create"),
    ],
)
def test_compare_scope_and_period(db, country, institution, period, expected):
    seed(db)
    enqueue(db, "paper", "Economic growth", source=2)
    job = dict(db.claim_next(NOW), country=country, institution=institution)
    label = Label(True, "발표", "GDP", period)
    match = match_event(db, Answers(), job, label)
    assert match.action == expected
    assert match.event_id == ("growth" if expected == "attach" else None)


def test_same_value_later_estimate_is_still_follow_up(db):
    seed(db)
    enqueue(db, "third", "Gross Domestic Product (Third Estimate), 3rd Quarter 2026")
    job = dict(db.claim_next(NOW), country="US", institution="BEA")
    match = match_event(db, Answers(DUP), job, GDP)
    assert (match.event_id, match.action, match.relation) == ("growth", "update", "후속")


@pytest.mark.parametrize(
    "headline, scope",
    [
        ("GDP, 3rd Quarter 2026", {}),
        ("GDP (Third Estimate), 2nd Quarter 2026", {}),
        ("GDP (Third Estimate), 3rd Quarter 2026", {"institution": "Other"}),
        ("GDP (Third Estimate), 3rd Quarter 2026", {"country": "GB"}),
        ("GDP (Third Estimate), 3rd Quarter 2026", {"institution": None}),
        ("GDP (Second Estimate), 3rd Quarter 2026", {}),
        ("GDP (Third Estimate), 3rd Quarter 2026 — correction", {}),
    ],
)
def test_stage_rule_is_narrow(db, headline, scope):
    region = {"country": "US", "institution": "BEA"} | scope
    seed(db, **region)
    enqueue(db, "other", headline)
    job = db.claim_next(NOW) | region
    answers = Answers(DUP)
    match = match_event(db, answers, job, GDP)
    assert match.action == "attach" and not answers.items


def test_estimate_order_persists_and_never_reverses(db):
    from app.classify import apply_classified

    def publish(name, stage, days, *, source=1, body="Stable growth. " * 45):
        title = f"GDP ({stage} Estimate), Third Quarter 2026"
        enqueue(db, name, title, NOW - timedelta(days=days), source, body)
        job = dict(db.claim_next(NOW), country="US", institution="BEA")
        result = apply_classified(db, Answers(), job, GDP, lambda _: CARD, now=NOW)
        return result["action"], result["revision"]

    assert publish("advance", "Advance", 60) == ("create", 1)
    assert publish("second", "Second", 30) == ("update", 2)
    assert publish("early", "Third", 40) == ("attach", 2)
    assert publish("media", "Third", 3, source=2) == ("attach", 2)
    assert publish("brief", "Third", 2, body="Short") == ("attach", 2)
    assert publish("third", "Third", 1) == ("update", 3)
    assert publish("late", "Second", 0) == ("attach", 3)
    with db.transaction() as c:
        assert [tuple(r) for r in c.execute("SELECT release_stage,revision FROM events")] == [
            ("third", 3)
        ]
        assert c.execute("SELECT count(*) FROM event_versions").fetchone()[0] == 3
        assert c.execute("SELECT count(*) FROM articles WHERE state='done'").fetchone()[0] == 7
        assert (
            c.execute("SELECT count(*) FROM event_updates WHERE change_ko='GDP 3차 추정'").fetchone()[0]
            == 3
        )


def test_worker_retries_invalid_new_then_excludes_without_reclaim(db):
    from app.pipeline import NewsWorker
    from app.rngd import RngdSettings

    settings = RngdSettings("https://rngd.test/v1", "dummy-key", "gen", "emb", 3, 5, max_retries=0)
    worker = NewsWorker(db, settings, company_ids=[])
    label = {"us_economy": True, "type": "발표", "topic": "없음", "period": "없음"}
    invalid = {"event": 1, "relation": "신규"}
    stub = Answers(label, CARD, label, invalid, invalid, label, DUP, dict(label, type="해설"))
    worker.client.generate_json = stub.generate_json
    enqueue(db, "rule", "Rule announced")
    first = worker.run_once(now=NOW)
    assert first["action"] == "create"
    enqueue(db, "again", "Rule restated", source=2)
    pending = worker.run_once(now=NOW)
    assert (pending["state"], pending["reason"]) == ("pending", "invalid_generation")
    assert worker.run_once(now=NOW + timedelta(seconds=59)) is None
    later = NOW + timedelta(minutes=1)
    retry = worker.run_once(now=later)
    assert (retry["action"], retry["event_id"], retry["revision"]) == ("attach", first["event_id"], 1)
    enqueue(db, "comment", "Commentary", source=2)
    assert worker.run_once(now=later)["state"] == "excluded"
    assert worker.run_once(now=later + timedelta(days=1)) is None
    assert not stub.items
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM event_versions").fetchone()[0] == 1
        assert [tuple(r) for r in c.execute("SELECT state,tries FROM articles ORDER BY id")] == [
            ("done", 1),
            ("done", 2),
            ("excluded", 1),
        ]
