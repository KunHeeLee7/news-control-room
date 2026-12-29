"""Run one shared company judgment outside read requests. No model calls under SQLite locks."""

from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from weakref import WeakValueDictionary

from .company_knowledge import versions_at
from .db import Database, time_of
from .match_store import VisibleMatch, _snapshot, _write_match, visible_match
from .matches import Lookup, MatchInput, judge

Key = tuple[str, int, str]

# One analysis worker process for the demo. Unused key locks disappear after the last waiter.
_locks = WeakValueDictionary()
_guard = Lock()


def _lock_for(db, key):
    with _guard:
        return _locks.setdefault((db.path.resolve(), key), Lock())


@dataclass(frozen=True)
class _Plan:
    event: MatchInput
    versions: dict
    match_id: int | None
    judged_at: str | None


def _plan(
    c, key: Key, retry_unresolved: bool, *, failed_at: tuple[int, str | None] | None = None
) -> _Plan | None:
    if not c.execute("SELECT 1 FROM events WHERE id=? AND revision=?", key[:2]).fetchone():
        return None
    prior = c.execute(
        """SELECT match_id,state,relation,judged_at FROM event_companies
           WHERE event_id=? AND revision=? AND company_id=?""",
        key,
    ).fetchone()
    if failed_at is not None and (
        not prior or prior["state"] != "failed" or (prior["match_id"], prior["judged_at"]) != failed_at
    ):
        return None
    if prior and prior["state"] in ("held", "failed") and not retry_unresolved:
        return None
    if prior and prior["relation"] == "unrelated":
        return None

    event, _ = _snapshot(c, *key)
    versions = versions_at(c, event.company_id, time_of(event.published_at))
    if prior is None:
        return _Plan(event, versions, None, None)
    if prior["state"] == "done":
        refs = c.execute(
            "SELECT * FROM match_evidence WHERE match_id=?", (prior["match_id"],)
        ).fetchall()
        # v2 multi-paragraph decisions have no recoverable priority. Rejudge only on request.
        columns = refs[0].keys() if refs else ()
        needs_order = (
            retry_unresolved
            and "evidence_rank" in columns
            and any(r["evidence_rank"] is None for r in refs)
        )
        # No version is eligible while a newer filing is being prepared. Wait for that one.
        superseded = versions and any(
            r["doc_id"] not in versions
            or versions[r["doc_id"]]["document_version"] > r["document_version"]
            for r in refs
        )
        if not needs_order and not superseded:
            return None
    return _Plan(event, versions, prior["match_id"], prior["judged_at"])


def ensure_match(
    db: Database,
    event_id: str,
    revision: int,
    company_id: str,
    *,
    lookup: Lookup,
    generate: Callable[[str], str],
    retry_unresolved: bool = False,
) -> VisibleMatch | None:
    """Worker entry point. Reads use visible_match directly, even during a review."""
    key = event_id, revision, company_id
    with _lock_for(db, key):
        with db.transaction() as c:
            plan = _plan(c, key, retry_unresolved)
        if plan is not None:
            result = judge(plan.event, lookup=lookup, generate=generate)
            with db.transaction(write=True) as c:
                # A follow-up, another writer or a new eligible filing can arrive during generation.
                if _plan(c, key, retry_unresolved) == plan:
                    _write_match(db, c, result, replace_id=plan.match_id)
        return visible_match(db, *key)


def correction_targets(db: Database, company_id: str, document_id: str, version: int) -> list[Key]:
    """After indexing a correction, find current judgments citing superseded versions of that document."""
    if type(version) is not int or version < 1:
        raise ValueError("Expected a positive filing version")
    with db.transaction() as c:
        # A correction applies from publication until the next version. Read this document once,
        # rather than reading the company's entire filing history for each candidate event.
        releases = c.execute(
            """SELECT document_version,published_at FROM company_documents
               WHERE company_id=? AND doc_id=? AND document_version>=? ORDER BY document_version""",
            (company_id, document_id, version),
        ).fetchall()
        if not releases or releases[0]["document_version"] != version:
            return []
        start = time_of(releases[0]["published_at"])
        end = min((time_of(r["published_at"]) for r in releases[1:]), default=None)
        candidates = c.execute(
            """SELECT DISTINCT m.event_id,m.revision,m.company_id,e.published_at
               FROM match_evidence r
               JOIN event_companies m ON m.match_id=r.match_id AND m.company_id=r.company_id
               JOIN events e ON e.id=m.event_id AND e.revision=m.revision
               WHERE r.company_id=? AND r.doc_id=? AND r.document_version<?
               AND m.state='done' AND m.relation IN ('direct','indirect')
               ORDER BY m.event_id""",
            (company_id, document_id, version),
        )
        targets = []
        for row in candidates:
            at = time_of(row["published_at"])
            if start <= at and (end is None or at < end):
                targets.append((row["event_id"], row["revision"], company_id))
        return targets
