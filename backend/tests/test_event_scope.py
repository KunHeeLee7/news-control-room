"""Exercise the server-owned lookup result through classification and SQLite commits."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_classify import CARD, SALES, T, apply, claim

from app.classify import Label, apply_classified, match_event
from app.db import Database, StaleCandidate, StaleWork

POLICY = Label(True, "발표")
RETAIL = Label(True, "발표", **SALES)
US = {"country": "US", "institution": "Census"}


@pytest.fixture
def db(tmp_path):
    store = Database(tmp_path / "scope.sqlite3")
    store.source("Census", "official", "https://example.org/agency", 1)
    store.source("News", "news", "https://example.org/feed", 15)
    yield store
    with store.transaction() as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


class Reply:
    def __init__(self, relation):
        self.relation = relation
        self.calls = 0

    def generate_json(self, *args, **kwargs):
        self.calls += 1
        return {"event": 0 if self.relation == "신규" else 1, "relation": self.relation}


def seed(db, name, scope, label=RETAIL, day=0):
    job = claim(db, name, days=day) | scope
    match = match_event(db, None, job, label)
    assert match.action == "create"
    apply(db, job, match, SALES if label == RETAIL else {}, name)


def test_policy_two_connections_one_card_and_no_lost_article(db):
    workers = [Database(db.path), Database(db.path)]
    jobs = [claim(db, title) for title in ("US export rules changed", "New US export rules")]
    barrier = Barrier(2, timeout=10)

    def run(store, job):
        def draft(match):
            assert match.action == "create" and match.candidates == []
            barrier.wait()
            return CARD | {"title_ko": "수출 통제 발표"}

        compare = Reply("중복")
        result = apply_classified(store, compare, job, POLICY, draft, now=T)
        return result["action"], compare.calls

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(run, workers, jobs))
    assert sorted(outcomes) == [("attach", 1), ("create", 0)]
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM event_versions").fetchone()[0] == 1
        assert tuple(
            c.execute("""SELECT count(*),count(DISTINCT event_id)
                                  FROM articles WHERE state='done'""").fetchone()
        ) == (2, 1)


def test_other_policy_created_during_inference_can_still_be_new(db):
    seed(db, "old", {}, POLICY)
    job = claim(db, "export policy")

    class ConcurrentReply(Reply):
        def generate_json(self, *args, **kwargs):
            # This write must succeed before the first model call returns.
            other = Database(db.path)
            trade = claim(other, "tariff policy")
            new = match_event(other, Reply("신규"), trade, POLICY)
            apply(other, trade, new, {}, "trade")
            return super().generate_json(*args, **kwargs)

    stale = match_event(db, ConcurrentReply("신규"), job, POLICY)
    with pytest.raises(StaleCandidate):
        apply(db, job, stale, {}, "export")
    retry = match_event(db, Reply("신규"), job, POLICY)
    assert len(retry.candidates) == 2
    assert apply(db, job, retry, {}, "export")["action"] == "create"


@pytest.mark.parametrize("label", [RETAIL, POLICY])
@pytest.mark.parametrize(
    "other",
    [
        US | {"country": "UK"},
        US | {"institution": "BEA"},
        {"country": "US"},
        {},
    ],
)
def test_only_compatible_scope_reaches_label_or_model(db, label, other):
    seed(db, "right", US, label)
    seed(db, "wrong", other, label, day=1)
    job = claim(db, "report from another publisher", news=False, days=2) | {
        "country": "  us ",
        "institution": "ＣＥＮＳＵＳ",
    }
    model = Reply("중복")
    match = match_event(db, model, job, label)
    assert [x["event_id"] for x in match.candidates] == ["right"]
    assert match.event_id == "right"
    assert model.calls == (0 if label == RETAIL else 1)
    result = apply(db, job, match, SALES if label == RETAIL else {})
    assert result["action"] == "promote" and result["revision"] == 2


@pytest.mark.parametrize("label", [RETAIL, POLICY])
def test_missing_scope_never_picks_known_institution(db, label):
    seed(db, "known", US, label)
    job = claim(db, "unknown institution")
    match = match_event(db, None, job, label)
    assert match.action == "create" and not match.candidates
    assert apply(db, job, match, SALES if label == RETAIL else {}, "unknown")["revision"] == 1


def test_conflict_and_scope_change_do_not_write(db):
    seed(db, "us", US)
    job = claim(db, "US retail") | US
    match = match_event(db, None, job, RETAIL)
    with pytest.raises(ValueError, match="institution"):
        apply(db, job, match, SALES | {"institution": "Other"})
    with db.transaction(True) as c:
        c.execute("UPDATE events SET country='UK' WHERE id='us'")
    with pytest.raises(StaleCandidate):
        apply(db, job, match, SALES)
    with db.transaction() as c:
        assert tuple(c.execute("SELECT state,event_id FROM articles WHERE id=2").fetchone()) == (
            "processing",
            None,
        )
        assert c.execute("SELECT count(*) FROM event_versions").fetchone()[0] == 1


def test_scope_does_not_come_from_publisher(db):
    seed(db, "us", US)
    job = claim(db, "another outlet") | US
    assert job["publisher"] != US["institution"]
    match = match_event(db, None, job, RETAIL)
    assert apply(db, job, match, SALES)["action"] == "attach"
    with db.transaction() as c:
        assert tuple(c.execute("SELECT country,institution FROM events").fetchone()) == ("US", "Census")


def test_unrelated_scope_never_forces_retry(db):
    job = claim(db, "US policy") | US
    earlier = match_event(db, None, job, POLICY)
    seed(db, "other", {"country": "UK"}, POLICY)
    assert apply(db, job, earlier, {}, "us")["action"] == "create"


@pytest.mark.parametrize("official_first", [True, False])
def test_official_and_news_retry_to_one_card(db, official_first):
    first = claim(db, "first", news=not official_first)
    second = claim(db, "second", news=official_first)
    drafts = []

    def draft(match):
        drafts.append(match.action)
        if len(drafts) == 1:
            apply_classified(db, None, first, POLICY, lambda _: CARD, now=T)
        return CARD

    compare = Reply("중복")
    saved = apply_classified(db, compare, second, POLICY, draft, now=T)
    assert compare.calls == 1
    assert drafts == (["create"] if official_first else ["create", "promote"])
    assert saved["revision"] == (1 if official_first else 2)
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert (
            c.execute("SELECT count(*) FROM articles WHERE event_id=?", (saved["event_id"],)).fetchone()[
                0
            ]
            == 2
        )


def test_second_stale_result_stops_and_preserves_job(db):
    job = claim(db, "first")
    model = Reply("신규")
    writes = []

    def draft(match):
        other = claim(db, f"interleaved {len(writes)}")
        result = apply_classified(db, Reply("신규"), other, POLICY, lambda _: CARD, now=T)
        writes.append(result["event_id"])
        return CARD

    with pytest.raises(StaleCandidate):
        apply_classified(db, model, job, POLICY, draft, now=T)
    assert len(writes) == 2 and model.calls == 1
    with db.transaction() as c:
        assert tuple(c.execute("SELECT state,event_id,tries FROM articles WHERE id=1").fetchone()) == (
            "processing",
            None,
            1,
        )
        assert c.execute("SELECT count(*) FROM events").fetchone()[0] == 2


def test_excluded_and_expired_jobs_are_not_retried(db):
    job = claim(db, "commentary")
    with pytest.raises(ValueError, match="Expected an event label"):
        apply_classified(db, None, job, Label(True, "해설"), None, now=T)
    drafts = []

    def draft(match):
        drafts.append(match.action)
        return CARD

    with pytest.raises(StaleWork):
        apply_classified(db, None, job, POLICY, draft, now=job["lease_until"])
    assert drafts == ["create"]
    with db.transaction() as c:
        assert not c.execute("SELECT 1 FROM events").fetchall()
