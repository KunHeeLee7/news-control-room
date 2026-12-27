"""Extract business and risks from inline XBRL annual reports, independent of the FY23 demo."""

import hashlib
import json
import re
from html.parser import HTMLParser

from . import company_knowledge as ck
from .db import stamp, time_of
from .sec_annual import COMPANIES, NAMES, UNCHANGED_ITEMS, Problem, url_for


class AnnualHTML(HTMLParser):
    BLOCKS = frozenset(
        {"p", "div", "td", "tr", "br", "li", "h1", "h2", "h3", "h4", "hr", "table", "section"}
    )
    SKIP = frozenset({"script", "style", "ix:header", "ix:hidden", "noscript", "template"})

    def __init__(self):
        super().__init__()
        self.rows = []
        self.buf = []
        self.ignore = []
        self.fields = {}
        self.field = None
        self.field_buf = []

    def flush(self):
        row = " ".join("".join(self.buf).replace("\u200b", "").replace("\xad", "").split())
        if row:
            self.rows.append(row)
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in {"ix:nonnumeric", "ix:nonfraction"}:
            key = (dict(attrs).get("name") or "").lower()
            if key in {
                "dei:entitycentralindexkey",
                "dei:documenttype",
                "dei:documentperiodenddate",
                "dei:tradingsymbol",
            }:
                self.field = key
                self.field_buf = []
        if tag in self.SKIP or (
            tag in {"span", "div", "p"}
            and re.search(
                r"(?:display\s*:\s*none|visibility\s*:\s*hidden)",
                dict(attrs).get("style") or "",
                re.IGNORECASE,
            )
        ):
            self.ignore.append(tag)
        elif self.ignore:
            if tag == self.ignore[-1]:
                self.ignore.append(tag)
        elif tag in self.BLOCKS:
            self.flush()

    def handle_data(self, text):
        if self.field:
            self.field_buf.append(text)
        if not self.ignore:
            self.buf.append(text)

    def handle_endtag(self, tag):
        if self.field and tag in {"ix:nonnumeric", "ix:nonfraction"}:
            self.fields.setdefault(self.field, set()).add(" ".join("".join(self.field_buf).split()))
            self.field = None
        if self.ignore:
            if tag == self.ignore[-1]:
                self.ignore.pop()
        elif tag in self.BLOCKS:
            self.flush()


HEAD = re.compile(
    r"^item\s*1\s*([ab]?)\s*[\.:–—-]*\s*(business|risk\s*factors|unresolved\s*staff\s*comments)\b",
    re.IGNORECASE,
)


def headings(rows):
    for i, line in enumerate(rows):
        if not line.lower().startswith("item"):
            continue
        match = HEAD.match(line)
        split = False
        if not match and len(line) < 16 and i + 1 < len(rows):
            match = HEAD.match(line + " " + rows[i + 1])
            split = True
        if match:
            topic = re.sub(r"\s+", "", match[2].lower())
            if (
                topic
                == {"": "business", "a": "riskfactors", "b": "unresolvedstaffcomments"}[match[1].lower()]
            ):
                yield i, match[1].lower(), i + 1 + int(split)


def chunks(rows):
    heading = []
    for row in rows:
        if re.fullmatch(
            r"(?:[\d.,$%•()−–—-]+|PART I|Item 1[ABC]?(?:, 1[ABC])?|Alphabet Inc\.|Apple Inc\. \| \d{4} Form 10-K \| \d+)",
            row,
            re.IGNORECASE,
        ):
            continue
        if row.isdecimal() or re.fullmatch(r"table of contents|index", row, re.IGNORECASE):
            continue
        if len(row) < 55 and not row.endswith("."):
            heading.append(row)
            if len(heading) < 5:
                continue
        elif heading:
            heading.append(row)
        if heading:
            row = " ".join(heading)
            heading = []
        while len(row) > 1800:
            cut = row.rfind(". ", 700, 1800)
            if cut < 0:
                cut = row.rfind(" ", 700, 1800)
            if cut < 0:
                raise Problem("oversized_token")
            yield row[: cut + 1].strip()
            row = row[cut + 1 :].strip()
        if row:
            yield row
    if heading:
        yield " ".join(heading)


def extract(raw, meta, *, form="10-K"):
    parser = AnnualHTML()
    try:
        parser.feed(raw.decode("utf-8-sig"))
        parser.close()
        parser.flush()
    except (UnicodeError, ValueError, AssertionError) as exc:
        raise Problem("malformed_html") from exc
    fields = parser.fields
    if (
        form not in ("10-K", "10-K/A")
        or fields.get("dei:documenttype") != {form}
        or {v.lstrip("0") for v in fields.get("dei:entitycentralindexkey", ())} != {str(meta["cik"])}
    ):
        raise Problem("filing_identity")
    if meta["ticker"] not in fields.get("dei:tradingsymbol", set()):
        raise Problem("ticker_mismatch")
    rows = parser.rows
    bounds = list(headings(rows))
    for (a, one, start), (b, two, risk), (c, three, _) in reversed(
        list(zip(bounds, bounds[1:], bounds[2:]))
    ):
        if (one, two, three) != ("", "a", "b"):
            continue
        business = list(chunks(rows[start:b]))
        risks = list(chunks(rows[risk:c]))
        if min(sum(map(len, business)), sum(map(len, risks))) < 2000:
            continue
        return tuple([("Item 1", v) for v in business] + [("Item 1A", v) for v in risks])
    raise Problem("section_boundaries")


def register(db, folder, key, entry):
    if (
        key != entry["ticker"]
        or entry["cik"] != COMPANIES[key]
        or entry["amendment"]
        or set(entry["amendments"]) - UNCHANGED_ITEMS.get((key, entry["number"]), set())
        or entry["url"] != url_for(key, entry["number"], entry["name"])
        or time_of(entry["accepted"]) > time_of()
    ):
        raise Problem("metadata_mismatch")
    sha = entry["sha256"]
    if not re.fullmatch("[a-f0-9]{64}", sha):
        raise Problem("bad_digest")
    raw = (folder / (sha + ".htm")).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise Problem("bad_digest")
    parts = extract(raw, entry)
    data = ck._encode(parts)
    digest = hashlib.sha256(data).hexdigest()
    ko, en, aliases = NAMES[key]
    company = key.lower()
    doc_id = f"{company}-{entry['number']}"
    metadata = (company, entry["url"], stamp(entry["accepted"]), digest)
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en,aliases_json) VALUES(?,?,?,?,?) "
            "ON CONFLICT(company_id) DO NOTHING",
            (company, key, ko, en, json.dumps(aliases, ensure_ascii=False)),
        )
        if c.execute("SELECT ticker FROM companies WHERE company_id=?", (company,)).fetchone()[0] != key:
            raise Problem("company_mismatch")
        prev = c.execute(
            "SELECT company_id,url,published_at,content_hash FROM company_documents WHERE doc_id=? AND document_version=1",
            (doc_id,),
        ).fetchone()
        if prev and tuple(prev) != metadata:
            raise Problem("conflicting_version")
        if not prev:
            c.execute(
                "INSERT INTO company_documents(doc_id,document_version,company_id,url,published_at,content_hash) VALUES(?,1,?,?,?,?)",
                (doc_id, *metadata),
            )
        ck._store(ck._snapshot(db, digest), data)
    return ck.load_version(db, 1, company_id=company, document_id=doc_id)
