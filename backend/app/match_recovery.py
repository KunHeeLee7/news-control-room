"""Operator-selected recovery for a single current failed judgment. No background retries."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

import httpx

from .db import Database
from .grounding import VERSION as PREVIOUS
from .match_jobs import Key, _lock_for, _plan
from .match_store import _write_match
from .matches import PROMPT_VERSION, Relation, judge
from .quality import VERSION as SERVICE_VERSION
from .quality import enrich
from .rngd import RngdClient, RngdError, RngdSettings

if TYPE_CHECKING:
    from .filing_index import FilingIndex


@dataclass(frozen=True)
class FailedTarget:
    key: Key
    match_id: int
    judged_at: str | None


@dataclass(frozen=True)
class Recovery:
    state: Literal["stale", "limited", "failed", "held", "done"]
    relation: Relation | None = None


def failed_targets(
    db: Database, *, company_id: str | None = None, after_id: int = 0, limit: int = 50
) -> list[FailedTarget]:
    """Discover failures independently of references, which disappear after failed review."""
    if type(after_id) is not int or after_id < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Expected a nonnegative cursor and limit 1..100")
    with db.transaction() as c:
        rows = c.execute(
            """SELECT m.event_id, m.revision, m.company_id, m.match_id, m.judged_at
               FROM event_companies m JOIN events e ON e.id=m.event_id AND e.revision=m.revision
               WHERE m.state='failed' AND m.match_id>? AND (? IS NULL OR m.company_id=?)
               ORDER BY m.match_id LIMIT ?""",
            (after_id, company_id, company_id, limit),
        )
        return [FailedTarget((r[0], r[1], r[2]), r[3], r[4]) for r in rows]


def retry_failed(
    db: Database,
    target: FailedTarget,
    *,
    index: "FilingIndex",
    settings: RngdSettings,
    transport: httpx.BaseTransport | None = None,
    match_version=PROMPT_VERSION,
) -> Recovery:
    """Retry only the selected failure, using the worker DB for both evidence and quota."""
    client = RngdClient(
        replace(settings, max_retries=0),
        db=db,
        transport=transport,
        recovery_match_id=target.match_id,
        purpose="auto" if match_version == SERVICE_VERSION else None,
    )
    return _retry(db, target, index, client, match_version)


def _retry(db, target, index, client, match_version):
    settings = client.settings
    if (
        index.db.path != db.path
        or index.dimension != settings.dimension
        or index.collection.metadata.get("model") != settings.embedding_model
    ):
        raise ValueError("Recovery index must match the database, embedding model and dimension")
    key = target.key
    token = target.match_id, target.judged_at

    with _lock_for(db, key):
        with db.transaction() as c:
            plan = _plan(c, key, True, failed_at=token)
        if plan is None:
            return Recovery("stale")
        if not plan.versions:
            return Recovery("failed")

        event = enrich(db, plan.event) if match_version == SERVICE_VERSION else plan.event
        limited = False

        def lookup(*, company_id, event_at):
            nonlocal limited
            try:
                vector = client.embed(f"{event.title_ko} {event.summary_ko}")
            except RngdError as exc:
                limited = exc.code == "quota_exhausted"
                raise
            return index.search(
                vector,
                company_id=company_id,
                event_at=event_at,
                limit=5,
                **({"rank_for": event} if match_version == SERVICE_VERSION else {}),
            )

        def generate(prompt):
            nonlocal limited
            # Check relevance again before spending the second slot.
            with db.transaction() as c:
                if _plan(c, key, True, failed_at=token) != plan:
                    raise RuntimeError("Obsolete recovery")
            try:
                if match_version in (PREVIOUS, SERVICE_VERSION):
                    return client.generate_match(prompt)
                return client.generate(prompt)
            except RngdError as exc:
                limited = exc.code == "quota_exhausted"
                raise

        result = judge(event, lookup=lookup, generate=generate, prompt_version=match_version)
        if limited:
            return Recovery("limited")
        with db.transaction(write=True) as c:
            # Never publish a response to an obsolete revision or a changed set of filings.
            if _plan(c, key, True, failed_at=token) != plan:
                return Recovery("stale")
            _write_match(db, c, result, replace_id=target.match_id)
        return Recovery(result.state, result.relation)
