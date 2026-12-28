"""Real SQLite history and temporary Chroma, with deterministic model responses."""

from datetime import timedelta

import pytest

from app.classify import SAME, Label, match_event
from app.db import Database, stamp, time_of
from app.event_evaluation import Prediction, compare_event
from app.rngd import RngdError

T = time_of("2026-11-17T14:00:00Z")
DAY = timedelta(days=1)
US = timedelta(microseconds=1)
SALES = {"indicator": "소매판매", "period_key": "2026-10"}
LABEL = Label(True, "발표", **SALES)
POLICY = Label(True, "발표")


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "history.db", demo=True)
    database.source("Census", "official", "https://example.org/feed", 1)
    return database


class Model:
    def __init__(self, relation="중복", number=1):
        self.calls, self.batches, self.queries = [], [], []
        self.reply = {"event": number, "relation": relation}

    def generate_json(self, system, user, **kwargs):
        self.calls.append((system, user, kwargs))
        return self.reply

    def embed_batch(self, texts):
        self.batches.append(texts)
        return [[1.0, 0.0] if "우선" in text else [0.0, 1.0] for text in texts]

    def embed(self, text):
        self.queries.append(text)
        return [1.0, 0.0]


def article(at=T, aid=900):
    return {
        "article_id": aid,
        "kind": "news",
        "title": "Retail sales release",
        "published_at": stamp(at),
        "body": None,
    }


def put(db, name, at, *, topic=None, update=None, save_at=None, collected=None):
    item = {
        "published_at": at,
        "publisher": "Census",
        "body": "x" * 700,
        "title": f"Retail sales {name}",
        "url": f"https://example.org/{name}",
    }
    now = save_at or collected or at
    db.save_batch(1, [item], now=collected or at)
    job = db.claim_next(now)
    card = {
        "title_ko": name,
        "summary_ko": f"{name} 요약",
        "key_label": "지표",
        "key_value": "수치",
        "why_ko": "소매",
        "good_ko": "미정",
        "worry_ko": "미정",
        "importance": 3,
        "importance_reason": "소비",
    } | (topic or {})
    decision = {
        "action": "update" if update else "create",
        "relation": "후속" if update else "신규",
        "target_event_id": update,
        "card": card,
    }
    db.apply_result(job["article_id"], job["tries"], decision, now, new_id=name)
    return job["article_id"]


@pytest.mark.parametrize("exact", [True, False])
def test_replay_audit_as_of(db, exact):
    put(db, "later", T + DAY, topic=SALES)
    # The operational lookup deliberately handles out-of-order arrivals.
    assert db.compare_candidates(T, **(SALES if exact else {}))[0]["event_id"] == "later"
    client = Model()
    results = compare_event(db, client, article(), LABEL if exact else POLICY)
    assert set(results) == {"sqlite", "vector"}
    assert all(result == Prediction((), "신규", None) for result in results.values())
    assert not client.calls and not client.batches and not client.queries


def test_replay_audit_limit(db):
    for n in range(21):
        put(db, f"item{n:02d}", T - DAY)
    assert len(match_event(db, Model(), article(), POLICY).candidates) == 20
    client = Model(number=5)
    results = compare_event(db, client, article(), POLICY)
    assert [len(batch) for batch in client.batches] == [16, 5]
    assert client.queries == [article()["title"]]
    assert len(client.calls) == 2
    for result, (system, user, options) in zip(results.values(), client.calls, strict=True):
        assert len(set(result.candidates)) == len(result.candidates) == 5
        assert result.target == result.candidates[4]
        assert system == SAME and options == {"max_tokens": 200, "temperature": 0}
        assert "5. [" in user and "6. [" not in user
        assert result.target[0] in user.split("5. [")[1]


def test_restore_old_revision_and_no_automatic_match(db):
    put(db, "원본", T - DAY, topic=SALES)
    put(db, "정정", T + DAY, topic=SALES, update="원본")
    live = match_event(db, None, article(), LABEL)
    assert live.how == "label" and live.candidates[0]["revision"] == 2
    client = Model("신규", 0)
    before = compare_event(db, client, article(), LABEL)
    assert len(client.calls) == 2 and client.calls[0] == client.calls[1]
    assert "원본 요약" in client.calls[0][1] and "정정" not in client.calls[0][1]
    assert client.batches == [["원본\n원본 요약"]]
    assert all(r == Prediction((("원본", 1),), "신규", None) for r in before.values())
    after = compare_event(db, Model("후속"), article(T + 2 * DAY), LABEL)
    assert all(r == Prediction((("원본", 2),), "후속", ("원본", 2)) for r in after.values())
    assert before == compare_event(db, Model("신규", 0), article(), LABEL)
    with db.transaction() as c:
        assert tuple(c.execute("SELECT revision,index_state FROM events").fetchone()) == (2, "pending")
        assert c.execute("SELECT count(*) FROM event_versions").fetchone()[0] == 2


@pytest.mark.parametrize("when", [T, T + US])
def test_late_save_of_backdated_correction(db, when):
    put(db, "original", T - 2 * DAY)
    put(db, "corrected", T - DAY, update="original", save_at=when)
    client = Model()
    results = compare_event(db, client, article(), POLICY)
    assert all(r.target == ("original", 1) for r in results.values())
    assert all("corrected" not in call[1] for call in client.calls)


def test_current_article_and_later_revisions_of_its_event_are_excluded(db):
    put(db, "before", T - 4 * DAY)
    aid = put(db, "input", T - 3 * DAY, update="before")
    put(db, "after", T - 2 * DAY, update="before")
    results = compare_event(db, Model(), article(aid=aid), POLICY)
    assert all(r.candidates == (("before", 1),) for r in results.values())


def test_microsecond_cutoff_timezone_and_late_collection(db):
    put(db, "early", T - US)
    put(db, "boundary", T)
    put(db, "late", T - DAY, collected=T + DAY)
    incoming = article() | {"published_at": "2026-11-17T23:00:00+09:00"}
    results = compare_event(db, Model(), incoming, POLICY)
    assert all(r.candidates == (("early", 1),) for r in results.values())


def test_only_legacy_vector_has_60_day_window_and_ranks_by_cosine(db):
    put(db, "outside", T - 60 * DAY - US)
    put(db, "우선", T - 60 * DAY)
    put(db, "recent", T - US)
    client = Model()
    results = compare_event(db, client, article(), POLICY)
    assert results["sqlite"].candidates == (("recent", 1), ("우선", 1), ("outside", 1))
    assert results["vector"].candidates == (("우선", 1), ("recent", 1))
    assert "outside" not in str(client.batches)


def test_title_and_topic_search_are_separate_from_the_vector_baseline(db):
    put(db, "other period", T - 2 * DAY, topic=SALES | {"period_key": "2026-09"})
    put(db, "same period", T - DAY, topic=SALES)
    incoming = article() | {"title": "Unrelated wording"}
    results = compare_event(db, Model(), incoming, LABEL)
    assert results["sqlite"].candidates == (("same period", 1),)
    assert set(results["vector"].candidates) == {("same period", 1), ("other period", 1)}
    client = Model()
    no_topic = compare_event(db, client, incoming, POLICY)
    assert no_topic["sqlite"] == Prediction((), "신규", None)
    assert len(client.calls) == 1 and len(no_topic["vector"].candidates) == 2


def test_learned_period_does_not_rewrite_history(db):
    put(db, "original", T - DAY, topic={"indicator": "소매판매"})
    # An attach can fill the live period without creating a new version.
    with db.transaction(write=True) as c:
        c.execute("UPDATE events SET period_key='2026-10'")
    incoming = article() | {"title": "Unrelated wording"}
    client = Model()
    results = compare_event(db, client, incoming, LABEL)
    assert results["sqlite"].candidates == ()
    assert results["vector"].target == ("original", 1)
    assert "2026-10" not in client.calls[0][1]


def test_snapshot_shared_even_if_database_changes_during_embedding(db):
    put(db, "old", T - 2 * DAY)

    class Concurrent(Model):
        def embed_batch(self, texts):
            put(db, "newer", T - DAY, update="old")
            return super().embed_batch(texts)

    first = compare_event(db, Concurrent(), article(), POLICY)
    assert all(r.target == ("old", 1) for r in first.values())
    assert all(r.target == ("old", 2) for r in compare_event(db, Model(), article(), POLICY).values())


def test_index_cleanup_on_error_and_invalid_model_reply(db):
    import chromadb
    from chromadb.config import Settings

    store = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    count = store.count_collections()
    put(db, "base", T - DAY)

    class Broken(Model):
        def embed(self, text):
            raise RngdError("quota_exhausted")

    with pytest.raises(RngdError, match="quota_exhausted"):
        compare_event(db, Broken(), article(), POLICY)
    assert store.count_collections() == count
    client = Model(number=6)
    with pytest.raises(RngdError, match="invalid_generation"):
        compare_event(db, client, article(), POLICY)
    assert len(client.calls) == 2
    assert store.count_collections() == count


@pytest.mark.parametrize(
    "patch",
    [{"article_id": None}, {"article_id": True}, {"published_at": None}, {"published_at": "2026-11-17"}],
)
def test_invalid_input_cannot_use_wall_clock_or_omit_identity(db, patch):
    with pytest.raises(ValueError):
        compare_event(db, Model(), article() | patch, POLICY)
