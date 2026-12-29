"""SQLite persistence for contract C. Only verified, related judgments may be displayed."""

import json
import re
from dataclasses import dataclass

from . import indirect
from .company_knowledge import Paragraph, read_version, versions_at
from .db import Database, safe_url, stamp, time_of
from .matches import EvidencePair, MatchInput, MatchResult


@dataclass(frozen=True)
class ArticleSource:
    article_id: int
    published_at: str
    publisher: str
    title: str
    url: str


@dataclass(frozen=True)
class VisibleMatch:
    """Internal only. Each paragraph pairs with the same revision's article."""

    result: MatchResult
    ticker: str
    article: ArticleSource
    paragraphs: tuple[Paragraph, ...]
    review_issue: str | None = None

    @property
    def primary(self) -> Paragraph:
        """The same verified lead paragraph drives the public citation and the answer."""
        return self.paragraphs[0]


def _mention(body, name, *, position=0):
    """One contiguous passage from the linked official revision. No inference by name."""
    if not body or not name:
        return None
    pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.IGNORECASE)
    m = pattern.search(body, position)
    if not m:
        return None
    start = max(body.rfind("\n", 0, m.start()) + 1, m.start() - 300)
    stop = body.find("\n", m.end())
    text = body[start : min(stop if stop >= 0 else len(body), m.end() + 400)].strip()
    if re.search(r"https?://|www\.|[\w.+-]+@[\w.-]+", text, re.IGNORECASE):
        return None
    return text[:800]


def _snapshot(c, event_id, revision, company_id):
    row = c.execute(
        """SELECT v.snapshot_json, v.article_id, a.published_at, a.publisher, a.title, a.url, co.ticker,co.name_en,
               CASE WHEN v.prompt_version IN ('news-card-v4','news-card-v5') AND a.source_kind='official'
                    THEN a.body_text END AS official_text
           FROM event_versions v
           JOIN articles a ON a.id=v.article_id AND a.event_id=v.event_id AND a.state='done'
           JOIN companies co ON co.company_id=?
           WHERE v.event_id=? AND v.revision=?""",
        (company_id, event_id, revision),
    ).fetchone()
    if row is None:
        raise LookupError("Missing company, revision or source article")
    card = json.loads(row["snapshot_json"])
    if (card.get("id"), card.get("revision"), card.get("published_at")) != (
        event_id,
        revision,
        row["published_at"],
    ) or not row["published_at"]:
        raise ValueError("Article and event revision disagree")
    event = MatchInput(
        event_id=event_id,
        revision=revision,
        company_id=company_id,
        ticker=row["ticker"],
        title_ko=card["title_ko"],
        summary_ko=card["summary_ko"],
        article_id=row["article_id"],
        official_context=_mention(row["official_text"], row["name_en"]),
        published_at=stamp(row["published_at"]),
    )
    article = ArticleSource(
        row["article_id"], event.published_at, row["publisher"], row["title"], safe_url(row["url"])
    )
    return event, article


def load_match_input(db: Database, event_id: str, revision: int, company_id: str) -> MatchInput:
    """Build judge input from a persisted revision. Run search and generation outside the lock."""
    with db.transaction() as c:
        return _snapshot(c, event_id, revision, company_id)[0]


def _verify(db, c, result: MatchResult, *, documents=None, stored=False) -> VisibleMatch:
    event, article = _snapshot(c, result.event_id, result.revision, result.company_id)
    pairs = result.evidence_pairs
    if not 1 <= len(pairs) <= 100 or len(set(pairs)) != len(pairs):
        raise ValueError("Expected distinct evidence pairs")
    at = time_of(event.published_at)
    versions = versions_at(c, event.company_id, at)
    if documents is None:
        documents = {}
    verified = []
    superseded = False
    for pair in pairs:
        doc = pair.document_id
        if pair.article_id != event.article_id:
            raise ValueError("Article did not produce this revision")
        if doc not in versions or versions[doc]["document_version"] != pair.document_version:
            if not stored:
                raise ValueError("Filing unavailable for company at event time")
            superseded = True
        key = event.company_id, doc, pair.document_version
        if key not in documents:
            parts = read_version(
                db, c, pair.document_version, company_id=event.company_id, document_id=doc
            )
            documents[key] = {p.part_id: p for p in parts}
        part = documents[key].get(pair.part_id)
        if part is None or not part.text.strip() or safe_url(part.url) != part.url:
            raise ValueError("Missing paragraph or invalid filing URL")
        if time_of(part.published_at) > at:
            raise ValueError("Filing unavailable for company at event time")
        verified.append(part)
    # A valid historical reference can be replaced by a newer filing or overstate the inference.
    # Preserve it for backup verification while withholding it from public responses.
    issue = None
    if superseded:
        issue = "superseded_filing"
    elif result.relation == "indirect":
        issue = indirect.review_issue(event, verified[0], result.reason_ko, result.unknown_ko)
    return VisibleMatch(result, event.ticker, article, tuple(verified), issue)


def store_match(db: Database, result: MatchResult) -> int:
    """Insert once. Any invalid evidence or failed insert aborts the entire transaction."""
    with db.transaction(write=True) as c:
        return _write_match(db, c, result)


def _write_match(db, c, result: MatchResult, *, replace_id: int | None = None) -> int:
    """Called only under a write transaction. Replace a reviewed judgment and all its references together."""
    result = MatchResult.model_validate(result.model_dump())
    key = result.event_id, result.revision, result.company_id
    if not c.execute("SELECT 1 FROM events WHERE id=? AND revision=?", key[:2]).fetchone():
        raise ValueError("Obsolete event revision")
    checked = _verify(db, c, result) if result.evidence_pairs else None
    ranked = c.execute("PRAGMA user_version").fetchone()[0] >= 3
    if not ranked and len(result.evidence_pairs) > 1:
        raise ValueError("Multiple evidence pairs require a v3 database. Upgrade a restored copy.")
    fields = result.state, result.relation, result.reason_ko, result.unknown_ko, stamp()
    if replace_id is None:
        match_id = c.execute(
            """INSERT INTO event_companies
               (event_id,revision,company_id,state,relation,reason_ko,unknown_ko,judged_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (*key, *fields),
        ).lastrowid
    else:
        match_id = replace_id
        changed = c.execute(
            """UPDATE event_companies SET state=?,relation=?,reason_ko=?,unknown_ko=?,judged_at=?
               WHERE match_id=? AND event_id=? AND revision=? AND company_id=?""",
            (*fields, match_id, *key),
        )
        if changed.rowcount != 1:
            raise ValueError("Missing judgment for review")
        c.execute("DELETE FROM match_evidence WHERE match_id=?", (match_id,))
    if ranked:
        c.execute(
            "UPDATE event_companies SET evidence_count=? WHERE match_id=?",
            (len(result.evidence_pairs), match_id),
        )
    if checked:
        columns = "match_id,event_id,company_id,article_id,doc_id,document_version,section,part_id"
        if ranked:
            columns += ",evidence_rank"
        placeholders = ",".join("?" for _ in columns.split(","))
        c.executemany(
            f"INSERT INTO match_evidence ({columns}) VALUES ({placeholders})",
            [
                (
                    match_id,
                    result.event_id,
                    result.company_id,
                    checked.article.article_id,
                    p.document_id,
                    p.document_version,
                    p.section,
                    p.part_id,
                    *((rank,) if ranked else ()),
                )
                for rank, p in enumerate(checked.paragraphs, 1)
            ],
        )
    return match_id


def visible_match(db: Database, event_id: str, revision: int, company_id: str) -> VisibleMatch | None:
    """Recheck stored references. Bad evidence hides the whole match. DB failures propagate."""
    with db.transaction() as c:
        row = c.execute(
            """SELECT m.* FROM event_companies m
               JOIN events e ON e.id=m.event_id AND e.revision=m.revision
               WHERE m.event_id=? AND m.revision=? AND m.company_id=?
               AND m.state='done' AND m.relation IN ('direct','indirect')""",
            (event_id, revision, company_id),
        ).fetchone()
        if row is None:
            return None
        try:
            checked = read_verified_match(db, c, row)
            return None if checked.review_issue else checked
        except (LookupError, OSError, ValueError, OverflowError):
            return None


def read_verified_match(db, c, row, *, documents=None) -> VisibleMatch:
    """Caller selects a current related row. Use the same transaction for every source check."""
    event_id, revision, company_id = row["event_id"], row["revision"], row["company_id"]
    columns = row.keys()  # sqlite3.Row iterates over values.
    ranked = "evidence_count" in columns
    sql = "SELECT * FROM match_evidence WHERE match_id=?"
    if ranked:
        sql += " ORDER BY evidence_rank"
    refs = c.execute(sql, (row["match_id"],)).fetchall()
    if ranked:
        if row["evidence_count"] != len(refs) or any(
            ref["evidence_rank"] != rank for rank, ref in enumerate(refs, 1)
        ):
            raise ValueError("Missing or ambiguous evidence order")
    elif len(refs) != 1:
        raise ValueError("Legacy evidence needs a new judgment")
    if any((r["event_id"], r["company_id"]) != (event_id, company_id) for r in refs):
        raise ValueError("Stored evidence mismatch")
    result = MatchResult(
        event_id=event_id,
        revision=revision,
        company_id=company_id,
        state=row["state"],
        relation=row["relation"],
        reason_ko=row["reason_ko"],
        unknown_ko=row["unknown_ko"],
        evidence_pairs=tuple(
            EvidencePair(
                article_id=r["article_id"],
                document_id=r["doc_id"],
                document_version=r["document_version"],
                part_id=r["part_id"],
            )
            for r in refs
        ),
    )
    checked = _verify(db, c, result, documents=documents, stored=True)
    # Pydantic normalizes whitespace. Stored references must also match verbatim.
    if any(
        (r["doc_id"], r["part_id"], r["section"]) != (p.document_id, p.part_id, p.section)
        for r, p in zip(refs, checked.paragraphs, strict=True)
    ):
        raise ValueError("Stored evidence mismatch")
    return checked
