"""Resume current judgments that wait for a filing. One analysis process per DB, as in match_jobs."""

from .company_knowledge import load_version
from .db import time_of
from .filing_index import IndexUnavailable
from .grounding import VERSION as PREVIOUS
from .match_jobs import _lock_for, _plan
from .match_store import _write_match
from .matches import judge
from .quality import VERSION as SERVICE_VERSION
from .quality import enrich
from .rngd import RngdError


def enqueue(db, event_id, revision, companies):
    """Record the interruption point before any external calls, never reset a prior decision."""
    if not companies:
        return
    with db.transaction(write=True) as c:
        c.executemany(
            """INSERT INTO event_companies(event_id,revision,company_id,state,evidence_count)
               SELECT id,revision,?,'pending',0 FROM events WHERE id=? AND revision=?
               ON CONFLICT(event_id,revision,company_id) DO NOTHING""",
            [(company, event_id, revision) for company in companies],
        )


def candidates(db, companies, prompt_version):
    """Never judged, or citing a filing that a newer one may have replaced before the news."""
    if not companies:
        return []
    marks = ",".join("?" for _ in companies)
    with db.transaction() as c:
        return [
            tuple(row)
            for row in c.execute(
                f"""SELECT m.event_id,m.revision,m.company_id FROM event_companies m
                JOIN events e ON e.id=m.event_id AND e.revision=m.revision
                JOIN event_versions v ON v.event_id=m.event_id AND v.revision=m.revision
                WHERE m.company_id IN ({marks})
                  AND (m.state='pending' OR EXISTS (
                    SELECT 1 FROM match_evidence r
                    JOIN company_documents old USING (doc_id,document_version)
                    JOIN company_documents new ON new.company_id=m.company_id
                    WHERE r.match_id=m.match_id AND new.published_at>old.published_at
                      AND new.published_at<=e.published_at))
                  AND v.prompt_version IN ('news-card-v1','news-card-v2','news-card-v3','news-card-v4',?)
                ORDER BY m.match_id""",
                (*companies, prompt_version),
            )
        ]


def pending(c, key):
    """A row is bound to one revision. Never infer retry intent from held/failed."""
    plan = _plan(c, key, False)
    return plan if plan and plan.match_id else None


def readiness(db, index, key, cache):
    from chromadb.errors import ChromaError

    try:
        with db.transaction() as c:
            plan = pending(c, key)
            if not plan:
                return None, "stale"
            if not plan.versions:
                dates = [
                    r[0]
                    for r in c.execute(
                        "SELECT published_at FROM company_documents WHERE company_id=?", (key[2],)
                    )
                ]
                if not dates:
                    return None, "missing_filing"
                at = time_of(plan.event.published_at)
                if all(time_of(d) > at for d in dates):
                    return None, "future_only"
                return None, "tracking_pending"
    except (LookupError, ValueError, TypeError, OverflowError):
        return None, "invalid_source_or_time"
    if index is None:
        return None, "index_unavailable"
    for doc, row in plan.versions.items():
        signature = (
            key[2],
            doc,
            row["document_version"],
            row["content_hash"],
            row["url"],
            row["published_at"],
        )
        if signature not in cache:
            try:
                parts = load_version(db, row["document_version"], company_id=key[2], document_id=doc)
                _, errors = index.inspect_parts(parts)
                cache[signature] = "index_incomplete" if errors else "ready"
            except (ChromaError, IndexUnavailable, LookupError, ValueError, OSError):
                cache[signature] = "index_unavailable"
        if cache[signature] != "ready":
            return None, cache[signature]
    return plan, "ready"


def run_pending(worker, keys, *, only_one=False):
    """An idle tick or explicit ready signal processes at most one event revision."""
    cache = {}
    vector = None
    embed_failed = False
    states = {}
    db = worker.db
    selected = None
    blocked = away = False
    for key in keys:
        if blocked or away:
            break
        company = key[2]
        if selected and selected != key[:2]:
            continue
        with _lock_for(db, key):
            plan, reason = readiness(db, worker.index, key, cache)
            if not plan:
                if not only_one and reason != "stale":
                    states[company] = "pending"
                continue
            selected = key[:2]
            event = enrich(db, plan.event) if worker.match_version == SERVICE_VERSION else plan.event
            index_lost = False

            def request(send, text):
                nonlocal blocked, away
                try:
                    return send(text)
                except RngdError as exc:
                    blocked = exc.code in ("quota_exhausted", "run_budget")
                    away = exc.away
                    raise

            def lookup(*, company_id, event_at, snapshot=event):
                nonlocal vector, index_lost, embed_failed
                if embed_failed:
                    raise RuntimeError("Query embedding failed")
                if vector is None:
                    embed_failed = True
                    vector = request(worker.client.embed, f"{snapshot.title_ko} {snapshot.summary_ko}")
                    embed_failed = False
                try:
                    return worker.index.search(
                        vector,
                        company_id=company_id,
                        event_at=event_at,
                        limit=5,
                        **({"rank_for": snapshot} if worker.match_version == SERVICE_VERSION else {}),
                    )
                except IndexUnavailable:
                    index_lost = True
                    raise

            def generate(prompt, target=key, expected=plan):
                with db.transaction() as c:
                    if pending(c, target) != expected:
                        raise RuntimeError("Obsolete judgment")
                if worker.match_version in (PREVIOUS, SERVICE_VERSION):
                    return request(worker.client.generate_match, prompt)
                return request(worker.client.generate, prompt)

            codes = []
            fields = {}

            def explain(info, details=fields):
                details.update({k: info[k] for k in ("reason_ko", "unknown_ko")})

            result = judge(
                event,
                lookup=lookup,
                generate=generate,
                on_hold=codes.append,
                on_rejection=codes.append,
                on_invalid_fields=explain,
                prompt_version=worker.match_version,
            )
            if blocked:
                # No model verdict was obtained. Keep it in the durable queue for the next window.
                continue
            if result.state in ("held", "failed"):
                worker.diagnostics.append(
                    {
                        "article_id": event.article_id,
                        "company": company,
                        "stage": "match",
                        **fields,
                        "code": codes[0] if codes else "lookup_error",
                    }
                )
            # Only a verifiable loss of readiness may wait for another signal.
            # A search engine error with an intact index must not loop on every idle tick.
            if index_lost and readiness(db, worker.index, key, {})[1] != "ready":
                states[company] = "pending"
                continue
            with db.transaction(write=True) as c:
                if pending(c, key) != plan:
                    states[company] = "stale"
                    continue
                _write_match(db, c, result, replace_id=plan.match_id)
                states[company] = result.state
    if blocked or away:
        # The failed request was answered for above. Nothing was asked about the others, so they wait.
        for eid, rev, cid in keys:
            if (eid, rev) == selected and cid not in states:
                states[cid] = "pending"
    return selected, states
