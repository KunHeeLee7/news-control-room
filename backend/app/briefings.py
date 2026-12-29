"""Read-only company selection and evidence-backed briefings. No inference or feed cursor writes."""

from .db import Database, local, stamp, time_of
from .match_store import VisibleMatch, read_verified_match
from .schemas import BriefingCard, BriefingMatch, Briefings, Company, EventEvidence, FilingEvidence


class UnsupportedTicker(ValueError):
    """The full selection must consist of registered tickers."""


def list_companies(db: Database) -> list[Company]:
    with db.transaction() as c:
        return [
            Company(ticker=row["ticker"], name_ko=row["name_ko"])
            for row in c.execute("SELECT ticker,name_ko FROM companies ORDER BY ticker")
        ]


def _selection(c, values):
    requested = {}
    for value in values:
        for token in value.split(","):
            token = token.strip()
            if not token:
                continue
            if not token.isascii():
                raise UnsupportedTicker
            requested[token.upper()] = None
    if not requested:
        return {}
    supported = {
        row["ticker"].upper(): row["company_id"]
        for row in c.execute("SELECT company_id,ticker FROM companies")
    }
    if not requested.keys() <= supported.keys():
        raise UnsupportedTicker
    return {ticker: supported[ticker] for ticker in requested}


def filing_evidence(ticker: str, part) -> FilingEvidence:
    return FilingEvidence(
        document_id=part.document_id,
        document_version=part.document_version,
        part_id=part.part_id,
        published_on=time_of(part.published_at).date().isoformat(),
        section=part.section,
        label=f"{ticker} · {part.section}",
        url=part.url,
    )


def public_match(verified: VisibleMatch) -> BriefingMatch:
    # The whole set has been verified. Use the selected pair without exposing paragraph text.
    result, article, filing = verified.result, verified.article, verified.primary
    return BriefingMatch(
        ticker=verified.ticker,
        relation=result.relation,
        reason_ko=result.reason_ko,
        unknown_ko=result.unknown_ko,
        evidence=(
            EventEvidence(
                article_id=article.article_id,
                published_on=time_of(article.published_at).date().isoformat(),
                section="원문",
                label=f"{article.publisher} · {article.title}",
                url=article.url,
            ),
            filing_evidence(verified.ticker, filing),
        ),
    )


def list_briefings(db: Database, tickers: list[str]) -> Briefings:
    with db.transaction() as c:
        selected = _selection(c, tickers)
        at = stamp()
        checked_at = local(at)
        if not selected:
            return Briefings(checked_at=checked_at, analysis_status="ready", items=[])

        # Count unprocessed combinations without materializing an event x company cross join.
        published = c.execute("SELECT count(*) FROM events WHERE published_at<=?", (at,)).fetchone()[0]
        expected = published * len(selected)
        placeholders = ",".join("?" for _ in selected)
        rows = c.execute(
            f"""SELECT m.*,e.title_ko FROM event_companies m
                JOIN events e ON e.id=m.event_id AND e.revision=m.revision
                WHERE e.published_at<=? AND m.company_id IN ({placeholders})
                ORDER BY e.changed_at DESC,e.id""",
            (at, *selected.values()),
        )
        documents = {}
        cards = {}
        complete = failed = 0
        for row in rows:
            if row["state"] == "failed":
                failed += 1
                continue
            if row["state"] != "done":
                continue
            if row["relation"] == "unrelated":
                complete += 1
                continue
            try:
                verified = read_verified_match(db, c, row, documents=documents)
            except OSError:
                failed += 1
                continue
            except (ValueError, LookupError, OverflowError):
                # Incomplete references are awaiting review.
                continue
            if verified.review_issue:
                continue  # Superseded or needs review; do not count it as unrelated or complete.
            complete += 1
            eid = row["event_id"]
            match = public_match(verified)
            if eid not in cards:
                cards[eid] = BriefingCard(
                    event_id=eid, revision=row["revision"], title_ko=row["title_ko"], matches=[match]
                )
            else:
                cards[eid].matches.append(match)

        rank = {ticker: i for i, ticker in enumerate(selected)}
        for card in cards.values():
            card.matches.sort(key=lambda match: rank[match.ticker.upper()])
        if complete == expected:
            status = "ready"
        elif failed == expected:
            status = "unavailable"
        else:
            status = "partial"
        return Briefings(checked_at=checked_at, analysis_status=status, items=list(cards.values()))
