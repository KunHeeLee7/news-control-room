import hashlib
import json
import sqlite3

import pytest

from app import company_knowledge as ck
from app.db import Database, stamp
from app.demo_matches import EVENT, REPLY
from app.match_store import load_match_input, store_match, visible_match
from app.matches import MatchResult, judge

KEY = ("rule", 1, "chip")
AT = "2023-10-17T14:00:00Z"
NOW = "2026-12-26T14:00:00Z"


def publish(db, number, action="create", event_id="rule", url=None):
    source = db.source("BIS", "official", "https://example.org/feed", 1)
    article = {
        "publisher": "BIS",
        "url": url or f"https://example.org/article/{number}",
        "title": "Export rule",
        "body": "Policy " * 100,
        "published_at": AT,
    }
    db.save_batch(source, [article], now=NOW)
    job = db.claim_next(NOW)
    card = {
        "title_ko": EVENT.title_ko,
        "summary_ko": EVENT.summary_ko,
        "importance": 2,
        "key_label": "제품",
        "key_value": "반도체",
        "why_ko": "규제",
        "good_ko": "미정",
        "worry_ko": "수출",
        "importance_reason": "시연",
    }
    decision = {
        "action": action,
        "relation": {"create": "신규", "attach": "중복", "update": "후속"}[action],
        "target_event_id": None if action == "create" else event_id,
        "card": card,
    }
    db.apply_result(job["article_id"], job["tries"], decision, NOW, new_id=event_id)
    return job["article_id"]


def register(db, company="chip", doc="report", version=1, when="2023-02-24T00:00:00Z"):
    data = ck._encode((("Item 1", "Chips"), ("Item 1A", f"Exports {company} v{version}")))
    digest = hashlib.sha256(data).hexdigest()
    path = ck._snapshot(db, digest)
    ck._store(path, data)
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT OR IGNORE INTO companies VALUES(?,?,?,?, '[]')",
            (company, company.upper(), "반도체", company),
        )
        c.execute(
            "INSERT INTO company_documents VALUES(?,?,?,?,?,?)",
            (doc, version, company, f"https://example.org/{doc}/{version}", when, digest),
        )
    return path


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "matches.sqlite3", demo=True)
    register(db)
    publish(db, 1)
    return db


def decide(db, relation="indirect", numbers=(1,), version=1):
    parts = ck.load_version(db, version, company_id="chip", document_id="report")
    return judge(
        load_match_input(db, *KEY),
        lookup=lambda **_: parts,
        generate=lambda _: json.dumps(REPLY | {"relation": relation, "candidate_numbers": numbers}),
    )


def counts(db):
    with db.transaction() as c:
        return tuple(
            c.execute(
                "SELECT (SELECT count(*) FROM event_companies),(SELECT count(*) FROM match_evidence)"
            ).fetchone()
        )


@pytest.mark.parametrize("relation", ["direct", "indirect"])
def test_two_sources_after_reopening(db, relation):
    result = decide(db, relation, (2, 1))
    match_id = store_match(db, result)
    reopened = Database(db.path, demo=True)
    match = visible_match(reopened, *KEY)
    assert match.ticker == "CHIP" and match.result.relation == relation
    assert (
        match.result.unknown_ko == REPLY["unknown_ko"] and match.result.reason_ko == REPLY["reason_ko"]
    )
    assert match.article.url == "https://example.org/article/1" and match.article.published_at == stamp(
        AT
    )
    assert {p.url for p in match.paragraphs} == {"https://example.org/report/1"}
    assert {(p.section, p.part_id) for p in match.paragraphs} == {
        ("Item 1", "business-01"),
        ("Item 1A", "risk-01"),
    }
    assert set(match.result.evidence_pairs) == set(result.evidence_pairs)
    assert counts(reopened) == (1, 2)
    with reopened.transaction() as c:
        assert c.execute(
            "SELECT judged_at FROM event_companies WHERE match_id=?", (match_id,)
        ).fetchone()[0]
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize(
    "bad",
    [
        "other-event",
        "attached",
        "other-company",
        "future",
        "missing-part",
        "missing-version",
        "missing-doc",
        "duplicate",
    ],
)
def test_one_bad_reference_rejects_whole_set(db, bad):
    result = decide(db, numbers=(1, 2))
    first, second = result.evidence_pairs
    if bad == "other-event":
        change = {"article_id": publish(db, 2, event_id="other")}
    elif bad == "attached":
        change = {"article_id": publish(db, 2, "attach")}
    elif bad == "other-company":
        register(db, "cars", "cars-report")
        change = {"document_id": "cars-report"}
    elif bad == "future":
        register(db, doc="future", when="2023-10-17T23:00:00.000001+09:00")
        change = {"document_id": "future"}
    else:
        change = {
            "missing-part": {"part_id": "risk-99"},
            "missing-version": {"document_version": 5},
            "missing-doc": {"document_id": "ghost"},
            "duplicate": {"part_id": first.part_id},
        }[bad]
    invalid = result.model_copy(update={"evidence_pairs": (first, second.model_copy(update=change))})
    with pytest.raises(ValueError):
        store_match(db, invalid)
    assert counts(db) == (0, 0) and visible_match(db, *KEY) is None
    assert db.load_event("rule", NOW)["title_ko"] == EVENT.title_ko


def test_revision_is_not_just_event_id(db):
    result = decide(db)
    publish(db, 2, "update")
    assert load_match_input(db, *KEY).article_id == 1
    assert load_match_input(db, "rule", 2, "chip").article_id == 2
    with pytest.raises(ValueError):
        store_match(db, result.model_copy(update={"revision": 2}))
    assert counts(db) == (0, 0)


def test_as_of_cutoff_includes_exact_instant(db):
    old = decide(db)
    register(db, version=2, when="2023-10-17T23:00:00+09:00")
    with pytest.raises(ValueError):
        store_match(db, old)
    store_match(db, decide(db, version=2))
    assert visible_match(db, *KEY).paragraphs[0].document_version == 2


@pytest.mark.parametrize(
    ("state", "relation"), [("held", None), ("failed", None), ("done", "unrelated")]
)
def test_preserve_non_display_states(db, state, relation):
    result = (
        decide(db, relation, ())
        if relation
        else MatchResult(event_id="rule", revision=1, company_id="chip", state=state)
    )
    store_match(db, result)
    assert counts(db) == (1, 0) and visible_match(db, *KEY) is None
    with db.transaction() as c:
        assert tuple(c.execute("SELECT state,relation FROM event_companies").fetchone()) == (
            state,
            relation,
        )


def test_second_insert_failure_rolls_back_everything(db):
    with db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON match_evidence
                     WHEN EXISTS(SELECT 1 FROM match_evidence)
                     BEGIN SELECT RAISE(ABORT, 'reject second'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="reject second"):
        store_match(db, decide(db, numbers=(1, 2)))
    assert counts(db) == (0, 0) and visible_match(db, *KEY) is None


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE match_evidence SET section='Item 1' WHERE part_id='risk-01'",
        "UPDATE match_evidence SET part_id='risk-99' WHERE part_id='risk-01'",
        "UPDATE match_evidence SET part_id='risk-01 ' WHERE part_id='risk-01'",
        "DELETE FROM match_evidence",
        "UPDATE event_companies SET unknown_ko=' '",
        "UPDATE event_companies SET reason_ko='참조 https://example.org'",
        "UPDATE articles SET url='javascript:invalid'",
        "UPDATE company_documents SET url='file:///bogus'",
        "UPDATE company_documents SET published_at='2024-01-01T00:00:00Z'",
        "UPDATE articles SET published_at='2024-01-01T00:00:00Z'",
        "UPDATE event_versions SET snapshot_json='{}'",
    ],
)
def test_recheck_all_evidence_at_read(db, sql):
    store_match(db, decide(db, numbers=(1, 2)))
    assert visible_match(db, *KEY)
    with db.transaction(write=True) as c:
        c.execute(sql)
    assert visible_match(db, *KEY) is None


@pytest.mark.parametrize("missing", [True, False])
def test_missing_or_damaged_file(db, missing):
    path = next(db.path.with_name(db.path.name + ".filings").glob("*.json"))
    result = decide(db)
    store_match(db, result)
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"[]")
    assert visible_match(db, *KEY) is None
    with pytest.raises((ValueError, FileNotFoundError)):
        store_match(db, result)
    assert counts(db) == (1, 1)


@pytest.mark.parametrize(
    "change",
    [
        {"reason_ko": "https://example.org"},
        {"unknown_ko": None},
        {"evidence_pairs": ()},
        {"relation": "unrelated"},
    ],
)
def test_revalidate_bypassed_fields(db, change):
    with pytest.raises(ValueError):
        store_match(db, decide(db).model_copy(update=change))
    assert counts(db) == (0, 0)


def test_another_company_has_independent_judgment(db):
    register(db, "cars", "cars-report")
    first = decide(db)
    store_match(db, first)
    key = ("rule", 1, "cars")
    assert visible_match(db, *key) is None
    parts = ck.load_version(db, 1, company_id="cars", document_id="cars-report")
    second = judge(
        load_match_input(db, *key),
        lookup=lambda **_: parts,
        generate=lambda _: json.dumps(REPLY | {"relation": "direct"}),
    )
    store_match(db, second)
    with pytest.raises(sqlite3.IntegrityError):
        store_match(db, first)
    assert counts(db) == (2, 2)
    assert visible_match(db, *KEY).result == first
    assert visible_match(db, *key).result == second


def test_same_part_id_in_two_documents(db):
    register(db, doc="second")
    parts = [
        ck.load_version(db, 1, company_id="chip", document_id=doc)[0] for doc in ("report", "second")
    ]
    result = judge(
        load_match_input(db, *KEY),
        lookup=lambda **_: parts,
        generate=lambda _: json.dumps(REPLY | {"candidate_numbers": [1, 2]}),
    )
    store_match(db, result)
    assert visible_match(db, *KEY).paragraphs == tuple(parts)
