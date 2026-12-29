import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from match_cases import AT, KEY, counts, make_db, publish, register

from app.company_knowledge import load_version
from app.db import Database
from app.demo_matches import REPLY
from app.match_jobs import correction_targets, ensure_match
from app.match_store import load_match_input, store_match, visible_match
from app.matches import judge


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


class Probe:
    def __init__(self, db, doc="report", version=1, **reply):
        self.db = db
        self.doc = doc
        self.version = version
        self.reply = REPLY | reply
        self.searches = self.calls = 0

    def lookup(self, *, company_id, event_at):
        self.searches += 1
        return load_version(self.db, self.version, company_id=company_id, document_id=self.doc)

    def generate(self, prompt):
        self.calls += 1
        return json.dumps(self.reply)

    def run(self, key=KEY, **options):
        return ensure_match(self.db, *key, lookup=self.lookup, generate=self.generate, **options)


def record(db, key=KEY):
    with db.transaction() as c:
        row = c.execute(
            "SELECT * FROM event_companies WHERE event_id=? AND revision=? AND company_id=?", key
        ).fetchone()
        return dict(row) if row else None


def test_shared_result_survives_reopen_and_duplicate_news(db):
    model = Probe(db)
    first = model.run()
    assert first and (model.searches, model.calls) == (1, 1)
    before = record(db)
    publish(db, 2, "attach")
    other = Probe(Database(db.path, demo=True))
    assert model.run() == other.run() == first
    assert (model.searches, model.calls) == (1, 1)
    assert (other.searches, other.calls) == (0, 0)
    assert counts(db) == (1, 1) and record(db) == before


def test_simultaneous_requests_share_one_job(db):
    model = Probe(db)
    barrier = Barrier(8, timeout=15)

    def run(_):
        second = Database(db.path, demo=True)
        barrier.wait()
        return ensure_match(second, *KEY, lookup=model.lookup, generate=model.generate)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, range(8)))
    assert results[0] and all(item == results[0] for item in results)
    assert (model.searches, model.calls) == (1, 1) and counts(db) == (1, 1)


def test_follow_up_hides_previous_and_rejects_delayed_insert(db):
    model = Probe(db)
    old = model.run()
    publish(db, 2, "update")
    assert visible_match(db, *KEY) is None and model.run() is None
    assert model.calls == 1
    with pytest.raises(ValueError, match="Obsolete"):
        store_match(db, old.result)
    latest = model.run(("rule", 2, "chip"))
    assert latest.article.article_id == 2 and model.calls == 2
    assert record(db)["state"] == "done"  # Previous judgment remains historical.
    assert counts(db) == (2, 2)


@pytest.mark.parametrize("reply", [REPLY, REPLY | {"relation": "unrelated", "candidate_numbers": []}])
def test_late_worker_cannot_publish_after_new_revision(db, reply):
    started, resume = Event(), Event()
    model = Probe(db)

    def slow(prompt):
        started.set()
        assert resume.wait(15)
        return json.dumps(reply)

    new = ("rule", 2, "chip")
    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(ensure_match, db, *KEY, lookup=model.lookup, generate=slow)
        try:
            assert started.wait(15)
            publish(db, 2, "update")
            current = model.run(new)
            assert current.article.article_id == 2
        finally:
            resume.set()
        assert delayed.result(timeout=15) is None
    assert record(db) is None and counts(db) == (1, 1)
    assert visible_match(db, *new) == current


def test_another_writer_wins_without_being_overwritten(db):
    other = Probe(db, relation="direct")

    def publish_first(prompt):
        result = judge(load_match_input(db, *KEY), lookup=other.lookup, generate=other.generate)
        store_match(db, result)
        return json.dumps(REPLY)

    chosen = ensure_match(db, *KEY, lookup=other.lookup, generate=publish_first)
    assert chosen.result.relation == "direct" and counts(db) == (1, 1)


def test_only_current_citations_of_corrected_document_are_reviewed(db):
    register(db, doc="annual")
    register(db, "cars", "auto")
    publish(db, 2, event_id="other")
    publish(db, 3, event_id="earlier", when="2023-06-01T00:00:00Z")
    publish(db, 4, event_id="old")
    affected = Probe(db, candidate_numbers=[1, 2])
    affected.run()
    before = record(db)
    Probe(db).run(("old", 1, "chip"))
    publish(db, 5, "update", event_id="old")
    unaffected = {
        ("rule", 1, "cars"): Probe(db, "auto"),
        ("other", 1, "chip"): Probe(db, "annual"),
        ("earlier", 1, "chip"): Probe(db),
    }
    original = {key: (model.run(key), record(db, key)) for key, model in unaffected.items()}
    register(db, version=2, when=AT)
    assert visible_match(db, *KEY) is None
    assert correction_targets(db, "chip", "report", 2) == [KEY]
    assert correction_targets(db, "cars", "report", 2) == []
    assert correction_targets(db, "chip", "annual", 2) == []
    affected.version = 2
    affected.reply.update(candidate_numbers=[2], relation="direct")
    reviewed = affected.run()
    assert reviewed.result.relation == "direct"
    assert [part.document_version for part in reviewed.paragraphs] == [2]
    assert record(db)["match_id"] == before["match_id"]
    assert correction_targets(db, "chip", "report", 2) == []
    assert affected.run() == reviewed and affected.calls == 2
    for key, model in unaffected.items():
        assert original[key][0] and (model.run(key), record(db, key)) == original[key]
        assert model.calls == model.searches == 1


def test_future_correction_does_not_rewrite_past(db):
    model = Probe(db)
    first = model.run()
    register(db, version=2, when="2023-10-17T23:00:00.000001+09:00")
    assert correction_targets(db, "chip", "report", 2) == []
    assert model.run() == first and model.calls == 1


def test_judgment_is_kept_while_a_newer_filing_is_prepared(db):
    """No filing is eligible then. Judging without one would overwrite the result with "held"."""
    model = Probe(db)
    model.run()
    before = record(db)
    new = {"accepted": AT, "period": "2023-09-30", "state": "pending", "doc_id": "new"}
    folder = db.path.with_name(db.path.name + ".filings") / "tracking"
    folder.mkdir()
    (folder / "CHIP.json").write_text(json.dumps({"entries": {"new": new}}))
    assert visible_match(db, *KEY) is model.run() is None
    assert record(db) == before and (model.searches, model.calls) == (1, 1)


def test_superseded_correction_and_unknown_version_are_skipped(db):
    Probe(db).run()
    register(db, version=2, when="2023-10-10T01:00:00Z")
    register(db, version=3, when=AT)
    assert correction_targets(db, "chip", "report", 2) == []
    assert correction_targets(db, "chip", "report", 3) == [KEY]
    assert correction_targets(db, "chip", "report", 4) == []
    with pytest.raises(ValueError):
        correction_targets(db, "chip", "report", True)


@pytest.mark.parametrize("relation", ["indirect", "unrelated"])
def test_correction_while_model_runs_discards_obsolete_answer(db, relation):
    model = Probe(db, relation=relation, candidate_numbers=[] if relation == "unrelated" else [1])

    def correct(prompt):
        register(db, version=2, when=AT)
        return model.generate(prompt)

    assert ensure_match(db, *KEY, lookup=model.lookup, generate=correct) is None
    assert counts(db) == (0, 0)
    model.version = 2
    model.run()
    assert record(db)["relation"] == relation and model.calls == 2


def test_failed_review_rolls_back_and_remains_hidden(db):
    model = Probe(db)
    model.run()
    previous = record(db)
    register(db, version=2, when=AT)
    with db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER reject BEFORE INSERT ON match_evidence
                     BEGIN SELECT RAISE(ABORT,'review rejected'); END""")
    model.version = 2
    with pytest.raises(sqlite3.IntegrityError, match="review rejected"):
        model.run()
    assert previous == record(db) and counts(db) == (1, 1)
    assert visible_match(db, *KEY) is None and correction_targets(db, "chip", "report", 2) == [KEY]


@pytest.mark.parametrize(
    ("relation", "state"), [("unrelated", "done"), (None, "held"), ("invalid", "failed")]
)
def test_non_visible_results_do_not_trigger_repeat_calls(db, relation, state):
    model = Probe(db, relation=relation, candidate_numbers=[])
    assert model.run() is None and record(db)["state"] == state
    assert model.run() is None and model.calls == 1
    model.reply = REPLY
    retried = model.run(retry_unresolved=True)
    if state == "done":
        assert retried is None and model.calls == 1
    else:
        assert retried and model.calls == 2 and counts(db) == (1, 1)


def test_review_may_remove_relevance(db):
    Probe(db).run()
    register(db, version=2, when=AT)
    review = Probe(db, version=2, relation="unrelated", candidate_numbers=[])
    assert review.run() is None and counts(db) == (1, 0)
    assert record(db)["relation"] == "unrelated"
    assert review.run() is None and review.calls == 1


def test_each_event_gets_only_its_own_effective_correction(db):
    early = ("early", 1, "chip")
    publish(db, 2, event_id="early", when="2023-04-01T01:00:00+01:00")
    model = Probe(db)
    model.run(early)
    model.run()
    register(db, version=2, when="2023-04-01T00:00:00Z")
    register(db, version=3, when=AT)
    assert correction_targets(db, "chip", "report", 2) == [early]
    assert correction_targets(db, "chip", "report", 3) == [KEY]
    assert Probe(db, version=2).run(early).paragraphs[0].document_version == 2
    assert Probe(db, version=3).run().paragraphs[0].document_version == 3
    assert correction_targets(db, "chip", "report", 2) == []
    assert correction_targets(db, "chip", "report", 3) == []


def test_pending_job_uses_existing_identity(db):
    with db.transaction(write=True) as c:
        original = c.execute(
            "INSERT INTO event_companies(event_id,revision,company_id) VALUES(?,?,?)", KEY
        ).lastrowid
    model = Probe(db)
    assert visible_match(db, *KEY) is None
    assert model.run() and record(db)["match_id"] == original
    assert model.run() and model.calls == 1


def test_readers_do_not_wait_for_initial_generation(db):
    model = Probe(db)

    def read_during_generation(prompt):
        assert visible_match(db, *KEY) is None
        publish(db, 2, "attach")
        return model.generate(prompt)

    first = ensure_match(db, *KEY, lookup=model.lookup, generate=read_during_generation)
    assert first and first.article.article_id == 1
    assert model.run() == first and model.calls == 1
