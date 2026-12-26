"""Publication evidence must survive storage, reload and a change of document version."""

import json
import shutil
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from match_cases import AT, KEY, make_db, publish, register
from test_match_jobs import Probe

from app import snapshots
from app.ask import Draft
from app.db import Database
from app.demo_matches import REPLY
from app.main import create_app
from app.match_jobs import ensure_match
from app.match_store import visible_match

QUESTION = {"question": "어떤 관련이 있어?", "event_id": "rule", "ticker": "CHIP"}


def check_routes(db, expected=None):
    seen = []

    def answer(data):
        seen.append(data.facts[1].text)
        return Draft(answer="공시에서 관련 내용을 확인했어요.", citations=(1, 2))

    with TestClient(create_app(db, answerer=answer)) as client:
        result = client.get("/briefings?tickers=CHIP")
        reply = client.post("/ask", json=QUESTION)
        assert result.status_code == reply.status_code == 200
        feed, body = result.json(), reply.json()
        if expected is None:
            assert feed["items"] == [] and feed["analysis_status"] == "partial"
            assert body["answer_status"] == "insufficient_evidence"
            assert body["evidence"] == [] and not seen
            return
        proof = feed["items"][0]["matches"][0]["evidence"]
        assert len(proof) == 2 and proof == body["evidence"]
        assert body["answer_status"] == "answered"
        assert proof[1]["part_id"] == expected.part_id
        assert proof[1]["document_id"] == expected.document_id
        assert proof[1]["document_version"] == expected.document_version
        assert seen == [expected.text]
        assert expected.text not in result.text and expected.text not in reply.text


@pytest.mark.parametrize("order", [[2, 1], [1, 2]])
def test_selection_survives_reopen_and_vacuum(tmp_path, order):
    db = make_db(tmp_path)
    worker = Probe(db, candidate_numbers=order)
    parts = worker.lookup(company_id="chip", event_at=AT)
    expected = tuple(parts[i - 1] for i in order)
    worker.run()
    check_routes(db, expected[0])
    with closing(sqlite3.connect(db.path)) as c:
        c.execute("VACUUM")
    reopened = Database(db.path, demo=True)
    assert visible_match(reopened, *KEY).paragraphs == expected
    check_routes(reopened, expected[0])


def test_correction_can_replace_priority(tmp_path):
    db = make_db(tmp_path)
    Probe(db, candidate_numbers=[1, 2]).run()
    register(db, version=2, when=AT)
    check_routes(db)
    worker = Probe(db, version=2, candidate_numbers=[2, 1])
    worker.run()
    check_routes(db, worker.lookup(company_id="chip", event_at=AT)[1])


def test_joint_evidence_must_abstain(tmp_path):
    db = make_db(tmp_path)
    worker = Probe(db)

    def abstain(prompt):
        assert "첫 번째" in prompt and "보류" in prompt
        return json.dumps(REPLY | {"relation": None, "candidate_numbers": []})

    ensure_match(db, *KEY, lookup=worker.lookup, generate=abstain)
    check_routes(db)


@pytest.mark.parametrize("missing", ["risk-01", "business-01"])
def test_no_fallback_after_partial_deletion(tmp_path, missing):
    db = make_db(tmp_path)
    Probe(db, candidate_numbers=[2, 1]).run()
    with db.transaction(write=True) as c:
        c.execute("DELETE FROM match_evidence WHERE part_id=?", (missing,))
    assert visible_match(db, *KEY) is None
    check_routes(db)


def legacy_db(tmp_path):
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as c, c:
        c.executescript(snapshots.V1_SQL.read_text("utf8"))
        c.executescript(snapshots.V2_SQL.read_text("utf8"))
        c.execute("PRAGMA user_version=2")
        c.execute("UPDATE service_state SET mode='demo'")
    db = Database(path, demo=True)
    register(db)
    publish(db, 1)
    return db


def version(db):
    with db.transaction() as c:
        return snapshots.validate(c, demo=True)


def restore_copy(db, tmp_path):
    backup = tmp_path / "copy.db"
    db.backup(backup)
    restored = Database.restore(backup, tmp_path / "restored.db", demo=True)
    shutil.copytree(str(db.path) + ".filings", str(restored.path) + ".filings")
    return restored


def test_legacy_single_and_ambiguous_upgrade(tmp_path):
    original = legacy_db(tmp_path)
    single = Probe(original).run().primary
    check_routes(original, single)
    copy = restore_copy(original, tmp_path)
    assert copy.upgrade() and version(copy) == 3 and not copy.upgrade()
    check_routes(copy, single)
    with original.transaction(write=True) as c:
        c.execute(
            """INSERT INTO match_evidence
               SELECT match_id,event_id,company_id,article_id,doc_id,document_version,'Item 1A','risk-01'
               FROM match_evidence"""
        )
    old = Database(original.path, demo=True)
    assert version(old) == 2
    check_routes(old)
    another = tmp_path / "another"
    another.mkdir()
    copy = restore_copy(old, another)
    assert copy.upgrade() and version(copy) == 3
    check_routes(copy)
    worker = Probe(copy, candidate_numbers=[2, 1])
    assert worker.run() is None and worker.calls == 0
    assert worker.run(retry_unresolved=True).primary.part_id == "risk-01"
    check_routes(copy, worker.lookup(company_id="chip", event_at=AT)[1])
    worker.run(retry_unresolved=True)
    assert worker.calls == 1
    assert version(old) == 2
    check_routes(old)


def test_legacy_multi_write_never_drops_order(tmp_path):
    db = legacy_db(tmp_path)
    with pytest.raises(ValueError, match="v3"):
        Probe(db, candidate_numbers=[2, 1]).run()
    with db.transaction() as c:
        assert not c.execute("SELECT 1 FROM event_companies").fetchone()
    assert version(db) == 2


def test_v2_upgrade_failure_is_atomic(tmp_path, monkeypatch):
    db = legacy_db(tmp_path)
    primary = Probe(db).run().primary

    def fail(conn):
        assert snapshots.validate(conn, demo=True) == 3
        raise sqlite3.DatabaseError("test rollback")

    with monkeypatch.context() as patch:
        patch.setattr(snapshots, "check_integrity", fail)
        with pytest.raises(sqlite3.DatabaseError, match="test rollback"):
            db.upgrade()
    assert version(db) == 2
    check_routes(db, primary)
    assert db.upgrade()
    check_routes(db, primary)


def test_duplicate_rank_rejected_and_gap_hidden(tmp_path):
    db = make_db(tmp_path)
    Probe(db, candidate_numbers=[2, 1]).run()
    with pytest.raises(sqlite3.IntegrityError), db.transaction(write=True) as c:
        c.execute("UPDATE match_evidence SET evidence_rank=1")
    with db.transaction(write=True) as c:
        c.execute("UPDATE match_evidence SET evidence_rank=3 WHERE evidence_rank=2")
    check_routes(db)


def test_same_paragraph_id_different_documents_after_restore(tmp_path):
    db = make_db(tmp_path)
    register(db, doc="z-report")
    parts = [Probe(db, doc).lookup(company_id="chip", event_at=AT)[0] for doc in ("report", "z-report")]
    ensure_match(
        db, *KEY, lookup=lambda **_: parts, generate=Probe(db, candidate_numbers=[2, 1]).generate
    )
    copy = restore_copy(db, tmp_path)
    assert visible_match(copy, *KEY).paragraphs == tuple(reversed(parts))
    check_routes(copy, parts[1])


def test_missing_rank_constraint_rejected(tmp_path):
    db = make_db(tmp_path)
    with db.transaction(write=True) as c:
        c.execute("DROP INDEX ix_match_evidence_rank")
    with pytest.raises(ValueError, match="schema"):
        Database(db.path, demo=True)
