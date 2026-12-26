"""Shared synthetic articles and filing snapshots for SQLite match tests."""

import hashlib

from app import company_knowledge as ck
from app.db import Database
from app.demo_matches import EVENT

KEY = ("rule", 1, "chip")
AT = "2023-10-17T14:00:00Z"
NOW = "2026-12-26T14:00:00Z"


def publish(db, number, action="create", event_id="rule", url=None, when=AT):
    source = db.source("BIS", "official", "https://example.org/feed", 1)
    article = {
        "publisher": "BIS",
        "url": url or f"https://example.org/article/{number}",
        "title": "Export rule",
        "body": "Policy " * 100,
        "published_at": when,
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


def make_db(tmp_path):
    db = Database(tmp_path / "matches.sqlite3", demo=True)
    register(db)
    publish(db, 1)
    return db


def counts(db):
    with db.transaction() as c:
        return tuple(
            c.execute(
                "SELECT (SELECT count(*) FROM event_companies),(SELECT count(*) FROM match_evidence)"
            ).fetchone()
        )
