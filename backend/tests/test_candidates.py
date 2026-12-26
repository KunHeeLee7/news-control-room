"""Fixed decisions for the SQLite path. These are not model accuracy tests."""

import sys
from datetime import timedelta

import pytest

from app.db import Database, StaleCandidate, time_of
from app.seed_demo import seed

T = time_of("2026-12-24T03:00:00Z")
GDP = {"country": "US", "institution": "BEA", "indicator": "GDP", "period_key": "2026-Q3"}
TITLE = "Real GDP third quarter"
CARD = {
    "title_ko": "미국 3분기 성장률 발표",
    "summary_ko": "성장률이 발표됐어요.",
    "key_label": "GDP",
    "key_value": "4.3%",
    "why_ko": "생산 변화",
    "good_ko": "성장",
    "worry_ko": "잠정치",
    "importance": 4,
    "importance_reason": "경제 전반",
}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "app.vectors", None)
    monkeypatch.setitem(sys.modules, "chromadb", None)
    db = Database(tmp_path / "events.sqlite3")
    db.source("BEA", "official", "https://example.org/official", 1)
    db.source("News", "news", "https://example.org/news", 15)
    return db


def claim(db, seq, *, title=TITLE, news=False, minutes=0, length=600):
    when = T + timedelta(minutes=minutes)
    row = {
        "title": title,
        "publisher": "News" if news else "BEA",
        "url": f"https://example.org/{seq}",
        "published_at": when,
        "body": None if news else "x" * length,
    }
    db.save_batch(2 if news else 1, [row], now=when)
    return db.claim_next(when)


def create(db, name="gdp", *, topic=GDP, **kwargs):
    job = claim(db, name, **kwargs)
    return db.apply_result(
        job["article_id"],
        job["tries"],
        {"action": "create", "relation": "신규", "card": CARD | topic},
        job["published_at"],
        new_id=name,
    )


def apply(db, job, candidates, *, target="gdp", action="attach", card=None):
    decision = {
        "target_event_id": target,
        "action": action,
        "relation": "후속" if action == "update" else "중복",
        "evidence_article_ids": [job["article_id"]],
    }
    if card is not None:
        decision["card"] = card
    return db.apply_result(
        job["article_id"], job["tries"], decision, job["published_at"], candidates=candidates
    )


def ids(rows):
    return [r["event_id"] for r in rows]


def test_fixed_sequence_and_notifications(db):
    assert db.find_candidates(TITLE, **GDP) == []
    first = create(db)
    before = db.load_lists(T)["checked_at"]
    news = claim(db, "wire", title="US output grows", news=True, minutes=1)
    candidates = db.find_candidates(news["title"], **GDP)
    assert ids(candidates) == ["gdp"]
    duplicate = apply(db, news, candidates)
    assert duplicate["revision"] == first["revision"] == 1
    assert duplicate["changed_at"] == first["changed_at"]
    delta = db.changes_since(before, T + timedelta(minutes=1))
    assert delta["events"] == []
    assert ids(db.find_candidates("US OUTPUT grows!")) == ["gdp"]

    release = claim(db, "next", title="Revised output estimate", minutes=2)
    matches = db.find_candidates(release["title"], **GDP)
    revised = apply(
        db,
        release,
        matches,
        action="update",
        card=CARD | {"key_value": "4.4%", "release_stage": "second", "period_key": None},
    )
    assert revised["revision"] == 2
    assert revised["changed_at"] > duplicate["changed_at"]
    now = T + timedelta(minutes=2)
    changed = db.changes_since(delta["checked_at"], now)
    assert [r["id"] for r in changed["events"]] == ["gdp"]
    assert db.changes_since(changed["checked_at"], now)["events"] == []
    reopened = Database(db.path)
    (current,) = reopened.find_candidates(TITLE, **GDP)
    assert (current["revision"], current["period_key"], current["release_stage"]) == (
        2,
        "2026-Q3",
        "second",
    )
    assert reopened.load_event("gdp", now)["key_value"] == "4.4%"
    with reopened.transaction() as c:
        assert c.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM articles WHERE event_id='gdp'").fetchone()[0] == 3
        assert [
            tuple(r) for r in c.execute("SELECT revision,action FROM event_versions ORDER BY revision")
        ] == [(1, "create"), (2, "update")]
        assert c.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize(
    "key,value",
    [("period_key", "2026-Q4"), ("country", "CA"), ("institution", "BLS"), ("indicator", "CPI")],
)
def test_same_title_conflict_never_revises_original(db, key, value):
    create(db)
    other = GDP | {key: value}
    assert db.find_candidates(TITLE, **other) == []
    job = claim(db, "wrong")
    with pytest.raises(ValueError, match="outside candidate"):
        apply(db, job, [])
    with pytest.raises(ValueError, match=key):
        apply(db, job, db.find_candidates(TITLE, **GDP), action="update", card=CARD | other)
    result = db.apply_result(
        job["article_id"],
        job["tries"],
        {"action": "create", "relation": "신규", "card": CARD | other},
        T,
        new_id="other",
    )
    assert result["revision"] == 1
    assert ids(db.find_candidates(TITLE, **other)) == ["other"]
    assert ids(db.find_candidates(TITLE, **GDP)) == ["gdp"]
    assert len(db.load_lists(T)["fresh"]) == 2


def test_title_only_and_metadata_rank(db):
    create(db, "legacy", topic={}, minutes=1)
    create(db, title="A different headline")
    assert ids(
        db.find_candidates(
            "REAL  GDP third quarter!", institution=" bea ", indicator="gdp", period_key="2026-q3"
        )
    ) == ["gdp", "legacy"]
    assert ids(db.find_candidates("미국 3분기 성장률 발표")) == ["legacy", "gdp"]
    assert ids(db.find_candidates("Real GDP quarterly estimate")) == ["legacy"]
    assert ids(db.find_candidates("unrelated", indicator="GDP", institution="BEA")) == ["gdp"]
    for title in ("", "% _", "GDP", " unrelated ", "' OR 1=1 --"):
        assert not db.find_candidates(title, country="US")
    assert not db.find_candidates("unrelated", institution="BEA")


def test_limit_distinct_and_stable(db):
    for i in range(7):
        create(db, str(i), minutes=i // 2)
    for i in range(3):
        job = claim(db, f"news-{i}", news=True, minutes=4)
        apply(db, job, db.find_candidates(TITLE), target="6")
    for _ in range(2):
        assert ids(db.find_candidates(TITLE, **GDP)) == ["6", "4", "5", "2", "3"]


def test_stale_candidate_rejected_atomically(db):
    create(db)
    old = db.find_candidates(TITLE)
    job = claim(db, "worker1", minutes=1)
    later = claim(db, "worker2", minutes=2)
    apply(db, job, old, action="update", card=CARD | {"key_value": "4.4%"})
    with pytest.raises(StaleCandidate):
        apply(db, later, old, action="update", card=CARD)
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM event_versions").fetchone()[0] == 2
        assert c.execute("SELECT count(*) FROM event_updates").fetchone()[0] == 2
        assert (
            c.execute("SELECT event_id FROM articles WHERE id=?", (later["article_id"],)).fetchone()[0]
            is None
        )
    assert apply(db, later, db.find_candidates(TITLE))["revision"] == 2


@pytest.mark.parametrize("minutes,length", [(1, 599), (-1, 700)])
def test_invalid_followup_only_adds_source(db, minutes, length):
    first = create(db)
    job = claim(db, "short-or-late", minutes=minutes, length=length)
    result = apply(db, job, db.find_candidates(TITLE), action="update", card=CARD)
    assert result == first | {"action": "attach"}
    # A short release can be linked without changing the card, but not shown early.
    if minutes > 0:
        assert len(db.load_event("gdp", T)["updates"]) == 1
    after = max(T, time_of(job["published_at"]))
    assert len(db.load_event("gdp", after)["updates"]) == 2


def test_specific_topic_outranks_newer_unknown_institution(db):
    create(db, title="First estimate")
    for seq in range(6):
        create(db, str(seq), topic=GDP | {"institution": None}, minutes=seq + 1)
    candidates = db.find_candidates(TITLE, **GDP)
    assert ids(candidates) == ["gdp", "5", "4", "3", "2"]


def test_bad_query_input_and_metadata_only(db):
    create(db)
    assert ids(db.find_candidates(None, **GDP)) == ["gdp"]
    assert not db.find_candidates("   ", indicator="  ")
    with pytest.raises(TypeError):
        db.find_candidates(TITLE, period_key=["2026-Q3"])


def test_first_official_release_replaces_news_card(db):
    create(db, news=True)
    job = claim(db, "official", length=20, minutes=-5)
    result = apply(db, job, db.find_candidates(TITLE, **GDP), action="promote", card=CARD)
    assert (result["action"], result["revision"]) == ("promote", 2)
    assert ids(db.find_candidates(TITLE, **GDP)) == ["gdp"]


def test_news_cannot_revise_even_with_candidate(db):
    first = create(db)
    job = claim(db, "wire", news=True, minutes=1)
    matches = db.find_candidates(TITLE, **GDP)
    with pytest.raises(ValueError, match="Only official"):
        apply(db, job, matches, action="update", card=CARD)
    assert apply(db, job, matches) == first | {"action": "attach"}


def test_demo_country_and_decimal_fragment_are_not_enough(tmp_path):
    demo = seed(tmp_path / "demo.sqlite3", T)
    title = demo.load_event("gdp", T)["title_ko"]
    # US GDP 4.3% and US prices 3.8% shared the country and a digit after tokenization.
    assert ids(demo.find_candidates(title)) == ["gdp"]
    assert ids(demo.find_candidates("미국 3분기 성장률 수정")) == ["gdp"]
