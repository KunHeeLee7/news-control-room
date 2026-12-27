"""Collect Form 8-K current reports for registered companies. No NPU key or filing index."""

import json
import re
from datetime import timedelta
from html.parser import HTMLParser

import httpx

from . import fed_feed as fed
from .db import stamp, time_of
from .fed_feed import FeedError
from .sec_annual import COMPANIES, Problem, url_for

INTERVAL = 15
LOOKBACK = timedelta(days=30)
# The item statement comes first, so a long agreement cannot hide the press release.
LEAD = 1500
LIMIT = 12_000
PATIENCE = timedelta(days=1)
STOP = ("http_403", "http_429", "http_503")
ITEMS = {
    "1.01": "Entry into a Material Definitive Agreement",
    "1.02": "Termination of a Material Definitive Agreement",
    "1.03": "Bankruptcy or Receivership",
    "1.05": "Material Cybersecurity Incidents",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition",
    "2.03": "Creation of a Direct Financial Obligation",
    "2.04": "Triggering Events for a Direct Financial Obligation",
    "2.05": "Costs Associated with Exit or Disposal Activities",
    "2.06": "Material Impairments",
    "3.01": "Notice of Delisting",
    "3.02": "Unregistered Sales of Equity Securities",
    "3.03": "Material Modification to Rights of Security Holders",
    "4.01": "Changes in Certifying Accountant",
    "4.02": "Non-Reliance on Previously Issued Financial Statements",
    "5.01": "Changes in Control",
    "5.02": "Departure or Appointment of Directors or Officers",
    "5.03": "Amendments to Articles or Bylaws",
    "5.07": "Submission of Matters to a Vote of Security Holders",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
}
# "Items 2.02 and 7.01." is one heading. "Item 2.02 of this report shall..." is body text.
_HEADING = re.compile(
    r"items?\s+(\d\.\d\d(?:(?:\s*,\s*|\s*,?\s*(?:and|&)\s+)\d\.\d\d)*)(?!\d)"
    r"(?!\s+(?:of|to|is|are|shall|above|below|and)\b)",
    re.IGNORECASE,
)
# "Meta Platforms, Inc. (the Company)" and "U.S. Government" are not sentence ends.
_SENTENCE = re.compile(
    r"(?<=[.!?”\"])(?<!\bInc\.)(?<!\bCorp\.)(?<!\bCo\.)(?<!\bLtd\.)(?<!\bNo\.)(?<!\bMr\.)(?<!\bMs\.)"
    r"(?<!\bDr\.)(?<!\b[A-Z]\.)\s+(?=[A-Z“\"•])"
)
_LEGAL = re.compile(r"deemed\W+(?:to be\W+)?filed|general instruction b\.2", re.IGNORECASE)
_VOID = {"area", "base", "br", "col", "hr", "img", "input", "link", "meta", "wbr"}
_BLOCK = {"p", "div", "tr", "li", "br", "table", "h1", "h2", "h3", "h4", "h5", "h6"}


def feed_url(ticker):
    return f"https://data.sec.gov/submissions/CIK{COMPANIES[ticker]:010d}.json"


class _Text(HTMLParser):
    """Visible lines only. Inline XBRL metadata is hidden inside the same document."""

    def __init__(self):
        super().__init__()
        self.lines = []
        self.line = []
        self.hidden = None
        self.depth = 0

    def flush(self):
        text = " ".join("".join(self.line).split())
        self.line.clear()
        if text:
            self.lines.append(text)

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            self.depth += tag == self.hidden
            return
        style = re.sub(r"\s", "", dict(attrs).get("style") or "").lower()
        if tag not in _VOID and (
            tag in ("title", "script", "style", "ix:header") or "display:none" in style
        ):
            self.hidden, self.depth = tag, 1
        elif tag in _BLOCK:
            self.flush()
        elif tag in ("td", "th"):
            self.line.append(" ")

    def handle_startendtag(self, tag, attrs):
        if not self.hidden and tag in _BLOCK:
            self.flush()

    def handle_endtag(self, tag):
        if self.hidden:
            self.depth -= tag == self.hidden
            if not self.depth:
                self.hidden = None
        elif tag in _BLOCK:
            self.flush()

    def handle_data(self, data):
        if not self.hidden:
            self.line.append(data)


def _lines(raw):
    text = raw.decode("utf-8", "replace")
    start = re.search(r"<html", text, re.IGNORECASE)
    if not start:
        raise FeedError("not_html")
    parser = _Text()
    parser.feed(text[start.start() :])
    parser.close()
    parser.flush()
    return parser.lines


def reports(ticker, raw, at):
    """Recent 8-K rows, oldest first. The accession number identifies one filing."""
    try:
        doc = json.loads(raw)
        if int(doc["cik"]) != COMPANIES[ticker] or ticker not in doc["tickers"]:
            raise FeedError("wrong_company")
        table = doc["filings"]["recent"]
        columns = [
            table[k]
            for k in ("form", "accessionNumber", "acceptanceDateTime", "items", "primaryDocument")
        ]
        rows = {}
        for form, number, when, items, name in zip(*columns, strict=True):
            if form not in ("8-K", "8-K/A") or not at - LOOKBACK < time_of(when) <= at:
                continue
            codes = [code.strip() for code in items.split(",") if code.strip()]
            if codes == ["9.01"]:
                continue  # Exhibits only, usually late financial statements.
            try:
                url = url_for(ticker, number, name)
            except Problem:
                url = ""  # Set this one filing aside later, not the whole company.
            row = {
                "form": form,
                "number": number,
                "accepted": stamp(when),
                "items": codes,
                "url": url,
            }
            if rows.setdefault(number, row) != row:
                raise FeedError("conflicting_id")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FeedError("invalid_submissions") from exc
    return sorted(rows.values(), key=lambda r: (r["accepted"], r["number"]))


def press_release(ticker, number, raw):
    """URL of the first HTML Exhibit 99 on SEC's filing index, or None."""
    page = raw.decode("utf-8", "replace")
    listed = False
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.IGNORECASE | re.DOTALL):
        cells = [
            " ".join(re.sub(r"<[^>]+>|&nbsp;", " ", cell).split())
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.IGNORECASE | re.DOTALL)
        ]
        if len(cells) < 4 or not cells[2]:
            continue
        listed = listed or cells[3] in ("8-K", "8-K/A")
        name = cells[2].split()[0]
        if cells[3].startswith("EX-99") and name.lower().endswith((".htm", ".html")):
            return url_for(ticker, number, name)
    if not listed:
        raise FeedError("invalid_index")
    return None


def statement(raw, items):
    """One list of lines per reported item, without the cover page, exhibits and signatures."""
    lines = _lines(raw)
    heads = [
        (i, set(re.findall(r"\d\.\d\d", m[1])))
        for i, line in enumerate(lines)
        if (m := _HEADING.match(line))
    ]
    last = heads[-1][0] if heads else 0
    end = next(
        (i for i in range(last + 1, len(lines)) if re.match("signature", lines[i], re.IGNORECASE)),
        len(lines),
    )
    found = {}
    for code in items:
        # A table of contents may list the same heading earlier.
        start = max((i for i, codes in heads if code in codes), default=None)
        if code == "9.01" or start is None or start in found:
            continue
        stop = min((i for i, _ in heads if i > start), default=end)
        found[start] = [text for line in lines[start:stop] if (text := _news(line))]
    sections = [section for section in found.values() if section]
    if not sections:
        raise FeedError("missing_items")
    return sections


def _news(line):
    """Drop the standard legal sentence, not the announcement sharing its paragraph."""
    if not _LEGAL.search(line):
        return line
    return " ".join(s for s in _SENTENCE.split(line) if not _LEGAL.search(s))


def _fit(lines, limit):
    """Whole paragraphs, then the opening sentences of the first one that is too long."""
    kept = []
    for line in lines:
        if len(line) >= limit:
            ends = [m.start() for m in _SENTENCE.finditer(line) if m.start() <= limit]
            kept.append(line[: ends[-1] if ends else max(line.rfind(" ", 0, limit), 0) or limit])
            break
        kept.append(line)
        limit -= len(line) + 1
    return kept


def compose(main, items, exhibit=None):
    sections = statement(main, items)
    release = []
    if exhibit is not None:
        try:
            release = _lines(exhibit)
        except FeedError:
            pass  # The statement alone is still the company's own report.
    if not release:
        return "\n".join(_fit([line for s in sections for line in s], LIMIT))
    share = max(LEAD // len(sections), 500)
    lead = [line for section in sections for line in _fit(section, share)]
    room = LIMIT - sum(len(line) + 1 for line in lead)
    return "\n".join(lead + _fit(release, room))


def title(name, row):
    parts = [ITEMS[code] for code in row["items"] if code in ITEMS]
    return f"{name} {row['form']}: " + ("; ".join(parts) or "Current Report")


def _download(ticker, row, get, *, last_try):
    main = get(row["url"])
    index = get(row["url"].rsplit("/", 1)[0] + f"/{row['number']}-index.htm")
    release = press_release(ticker, row["number"], index)
    exhibit = None
    if release:
        try:
            exhibit = get(release)
        except FeedError as exc:
            # Oversized financial tables add nothing to the item statement.
            if exc.code in STOP or (exc.code != "too_large" and not last_try):
                raise
    return compose(main, row["items"], exhibit)


def _collect(db, ticker, name, client, pause, sid, clock, position):
    def get(url):
        pause(1)
        return fed.request_bytes(client, url, clock)

    rows = reports(ticker, get(feed_url(ticker)), clock())
    current = {row["number"] for row in rows}
    skipped = {k: v for k, v in position.get("skipped", {}).items() if k in current}
    failing = {k: v for k, v in position.get("failing", {}).items() if k in current}
    fresh = []

    def save():
        cursor = json.dumps({"skipped": skipped, "failing": failing}, sort_keys=True)
        return db.save_batch(sid, fresh, cursor, now=clock())

    for row in rows:
        number = row["number"]
        if number in skipped:
            continue
        if row["url"]:
            with db.transaction() as c:
                if c.execute("SELECT 1 FROM articles WHERE url=?", (row["url"],)).fetchone():
                    continue
        item = {
            "url": row["url"],
            "title": title(name, row),
            "publisher": f"{name} · SEC {row['form']}",
            "published_at": row["accepted"],
        }
        last_try = number in failing and clock() >= time_of(failing[number]) + PATIENCE
        try:
            if not row["url"]:
                raise FeedError("invalid_path")
            item["body"] = _download(ticker, row, get, last_try=last_try)
        except httpx.HTTPError:
            save()  # Keep finished downloads. poll_source records the outage.
            raise
        except (FeedError, Problem) as exc:
            code = str(exc)
            if code in STOP:
                save()
                raise
            # A page may appear a little after the submission list. Other filings continue.
            if not last_try and (
                code.startswith("http_") or code in ("empty_response", "invalid_index")
            ):
                failing.setdefault(number, stamp(clock()))
                continue
            fed._archive(db, dict(item, reason=code), suffix="quarantine")
            skipped[number] = code
            failing.pop(number, None)
            continue
        failing.pop(number, None)
        fresh.append(item)
    saved = save()
    return {
        "status": "ok",
        "source_id": sid,
        "items": len(rows),
        "new": len(saved["new"]),
        "failing": len(failing),
        "quarantined": len(skipped),
    }


def user_agent(contact=None):
    return (
        f"NewsControlRoom student project {contact}"
        if contact
        else ("NewsControlRoom/0.1 (academic student project)")
    )


def sources(db, companies):
    """Registered companies with a known SEC number, keyed by their submission feed."""
    with db.transaction() as c:
        rows = c.execute(
            "SELECT company_id,ticker,name_en FROM companies ORDER BY company_id"
        ).fetchall()
    return {
        feed_url(r["ticker"]): r
        for r in rows
        if r["company_id"] in companies and r["ticker"] in COMPANIES
    }


def register(db, companies):
    """Create every source first, so the worker knows a filing's company before it arrives."""
    for url, row in sources(db, companies).items():
        db.source(source_name(row["name_en"]), "official", url, INTERVAL)


def source_name(name):
    return f"{name} · SEC 8-K"


def refused(db, urls, now):
    """SEC limits the whole client, so one refusal pauses every company, also after a restart."""
    marks = ",".join("?" for _ in urls)
    with db.transaction() as c:
        errors = [
            r[0].split("|", 1)
            for r in c.execute(
                f"SELECT last_error FROM sources WHERE feed_url IN ({marks}) AND instr(last_error,'|')",
                (*urls,),
            )
        ]
    return any(code in STOP and time_of(until) > time_of(now) for code, until in errors)


def poll(db, companies, client, *, now=None, pause):
    """One company at a time, below SEC's request limit. Stop early when SEC refuses access."""
    results = {}
    selected = sources(db, companies)
    if not selected or refused(db, tuple(selected), now):
        return {"status": "waiting", "new": 0, "companies": {}}
    for url, row in selected.items():
        ticker, name = row["ticker"], row["name_en"]

        def collect(sid, clock, position, ticker=ticker, name=name):
            return _collect(db, ticker, name, client, pause, sid, clock, position)

        try:
            result = fed.poll_source(db, source_name(name), url, INTERVAL, collect, now=now)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            result = {"status": "error", "error": type(exc).__name__}
        results[ticker] = result
        if result.get("error") in STOP:
            break
    states = [r["status"] for r in results.values()]
    return {
        "status": next((s for s in ("error", "ok") if s in states), "waiting"),
        "new": sum(r.get("new", 0) for r in results.values()),
        "companies": results,
    }
