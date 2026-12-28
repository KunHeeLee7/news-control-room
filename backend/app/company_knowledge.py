"""NVDA FY2023 demo ingestion. Versioned SQLite metadata and local paragraph snapshots."""

import argparse
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .db import ROOT, Database, stamp, time_of

DOC_ID = "nvda-fy23"
COMPANY = "nvda"
TICKER = "NVDA"
URL = "https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm"
# SEC Accepted (17:23:43 EST) is a proxy, not a measured dissemination timestamp.
ACCEPTED = "2023-02-24T22:23:43Z"
DEMO_PATH = ROOT / "data" / "filings" / "nvda.sqlite3"
START = "ITEM 1. BUSINESS"
RISK = "ITEM 1A. RISK FACTORS"
END = "ITEM 1B. UNRESOLVED STAFF COMMENTS"
LAYOUT = Path(__file__).with_name("nvda_fy23.json")


@dataclass(frozen=True)
class Paragraph:
    company_id: str
    ticker: str
    document_id: str
    document_version: int
    part_id: str
    published_at: str
    section: str
    text: str
    url: str


def extract_fy23(source: str) -> tuple[tuple[str, str], ...]:
    """Rebuild verified displayed paragraphs even if a text editor rewrapped the lines."""
    layout = json.loads(LAYOUT.read_text(encoding="utf-8"))
    text = " ".join(source.split())
    begin = text.rfind(START)
    end = text.find(END, begin)
    if begin < 0 or end < 0:
        raise ValueError("Missing NVDA filing boundaries")
    body = text[begin:end].strip()
    if hashlib.sha256(body.encode()).hexdigest() != layout["sha256"]:
        raise ValueError("Unexpected NVDA FY2023 source. Check the filing and text extraction.")

    rows = []
    offset = 0
    for size in layout["row_lengths"]:
        rows.append(body[offset : offset + size])
        offset += size + 1
    if " ".join(rows) != body or rows[layout["risk_start"]] != RISK:
        raise ValueError("Invalid paragraph boundaries")

    # Layout positions refer to this specific, hash-checked filing only.
    parts = []
    for i, row in enumerate(rows):
        if row.isdecimal() or row == "Table of Contents" or i in layout["skip"]:
            continue
        section = "Item 1" if i < layout["risk_start"] else "Item 1A"
        if i in layout["continuations"]:
            previous_section, previous = parts.pop()
            if previous_section != section:
                raise ValueError("Cannot join two sections")
            row = f"{previous} {row}"
        parts.append((section, row))
    return tuple(parts)


def _encode(parts: tuple[tuple[str, str], ...]) -> bytes:
    sections = [section for section, _ in parts]
    if set(sections) != {"Item 1", "Item 1A"} or sections != sorted(sections):
        raise ValueError("Expected business and risk paragraphs, in order")
    if any(not isinstance(text, str) or not text.strip() for _, text in parts):
        raise ValueError("Empty paragraph")
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()


def _snapshot(db: Database, digest: str) -> Path:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid document hash")
    return db.path.with_name(db.path.name + ".filings") / (digest + ".json")


def _store(path: Path, data: bytes) -> None:
    # Write a complete file before the metadata becomes visible. Never replace an old version.
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError("Damaged filing snapshot")
        return
    with TemporaryDirectory(dir=path.parent) as temp:
        tmp = Path(temp) / "snapshot"
        tmp.write_bytes(data)
        os.replace(tmp, path)


def _check_original(version: int, url: str, when: str, digest: str) -> None:
    if version == 1:
        expected = json.loads(LAYOUT.read_text(encoding="utf-8"))["snapshot_sha256"]
        if url != URL or when != stamp(ACCEPTED) or digest != expected:
            raise ValueError("Unexpected FY2023 version 1")


def register_version(
    db: Database,
    *,
    version: int,
    published_at: str,
    url: str,
    parts: tuple[tuple[str, str], ...],
) -> None:
    """Register a complete reviewed version. Corrections must have new source metadata."""
    if type(version) is not int or version < 1:
        raise ValueError("Expected a positive document version")
    if not isinstance(url, str) or not re.fullmatch(
        r"https://www\.sec\.gov/Archives/edgar/data/1045810/[0-9]{18}/[\w.-]+\.htm", url
    ):
        raise ValueError("Expected an NVIDIA SEC filing URL")
    if not isinstance(published_at, str) or not published_at.strip():
        raise ValueError("Missing publication time")
    when = stamp(published_at)
    data = _encode(parts)
    digest = hashlib.sha256(data).hexdigest()
    _check_original(version, url, when, digest)
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES (?,?,?,?) "
            "ON CONFLICT(company_id) DO NOTHING",
            (COMPANY, TICKER, "엔비디아", "NVIDIA"),
        )
        if (
            c.execute("SELECT ticker FROM companies WHERE company_id=?", (COMPANY,)).fetchone()[0]
            != TICKER
        ):
            raise ValueError("Company mismatch")
        rows = c.execute(
            "SELECT document_version,company_id,url,published_at,content_hash "
            "FROM company_documents WHERE doc_id=? ORDER BY document_version",
            (DOC_ID,),
        ).fetchall()
        if any(r["company_id"] != COMPANY for r in rows):
            raise ValueError("Document belongs to another company")
        metadata = (version, COMPANY, url, when, digest)
        prior = next((r for r in rows if r["document_version"] == version), None)
        if prior is not None:
            if tuple(prior) != metadata:
                raise ValueError("Conflicting document version")
        else:
            if version != len(rows) + 1 or (rows and when <= stamp(rows[-1]["published_at"])):
                raise ValueError("Expected the next version with a later publication time")
            if any(r["content_hash"] == digest or r["url"] == url for r in rows):
                raise ValueError("Duplicate content or source")
            c.execute(
                "INSERT INTO company_documents(doc_id,document_version,company_id,url,published_at,content_hash) "
                "VALUES(?,?,?,?,?,?)",
                (DOC_ID, *metadata),
            )
        _store(_snapshot(db, digest), data)


def load_version(
    db: Database, version: int, *, company_id: str = COMPANY, document_id: str = DOC_ID
) -> tuple[Paragraph, ...]:
    """Read a registered snapshot. NVDA remains the default for the FY2023 importer."""
    with db.transaction() as c:
        return read_version(db, c, version, company_id=company_id, document_id=document_id)


def versions_at(c, company_id, at):
    """Latest eligible revision per document, shared by search and evidence checks."""
    rows = c.execute(
        "SELECT doc_id,document_version,published_at,content_hash,url FROM company_documents "
        "WHERE company_id=? ORDER BY document_version",
        (company_id,),
    ).fetchall()
    eligible = {r["doc_id"]: r for r in rows if time_of(r["published_at"]) <= at}
    if not eligible or not re.fullmatch("[a-z]{1,10}", company_id):
        return eligible
    # Fail closed after a newly detected filing until its complete index is verified.
    path = c.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return eligible
    progress = Path(path + ".filings") / "tracking" / (company_id.upper() + ".json")
    try:
        state = json.loads(progress.read_text(encoding="utf-8"))
        entries = list(state["entries"].values())
        active = [r for r in entries if time_of(r["accepted"]) <= at]
        if not active:
            return eligible
        period = max(r["period"] for r in active)
        relevant = [r for r in active if r["period"] == period and r["state"] != "reviewed_unchanged"]
        if not relevant or any(r["state"] not in ("ready", "baseline") for r in relevant):
            return {}
        current = max(relevant, key=lambda r: (r["accepted"], r["number"]))
        doc = current["doc_id"]
        if doc not in eligible or eligible[doc]["url"] != current["url"]:
            return {}
        tracked = {r["doc_id"] for r in entries}
        return {k: v for k, v in eligible.items() if k == doc or k not in tracked}
    except FileNotFoundError:
        return eligible
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        return {}


def read_version(
    db: Database, c, version: int, *, company_id: str, document_id: str
) -> tuple[Paragraph, ...]:
    """Check metadata and content inside the caller's SQLite transaction."""
    if type(version) is not int or version < 1:
        raise ValueError("Expected a positive document version")
    row = c.execute(
        "SELECT d.url,d.published_at,d.content_hash,c.ticker FROM company_documents d "
        "JOIN companies c ON c.company_id=d.company_id "
        "WHERE d.doc_id=? AND d.document_version=? AND d.company_id=?",
        (document_id, version, company_id),
    ).fetchone()
    if row is None:
        raise LookupError("Unknown filing version")
    digest = row["content_hash"]
    if document_id == DOC_ID:
        if company_id != COMPANY or row["ticker"] != TICKER:
            raise ValueError("Company mismatch")
        _check_original(version, row["url"], row["published_at"], digest)
    data = _snapshot(db, digest).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Damaged filing snapshot")
    counts = {"Item 1": 0, "Item 1A": 0}
    result = []
    for section, text in json.loads(data):
        counts[section] += 1
        prefix = "business" if section == "Item 1" else "risk"
        result.append(
            Paragraph(
                company_id,
                row["ticker"],
                document_id,
                version,
                f"{prefix}-{counts[section]:02d}",
                row["published_at"],
                section,
                text,
                row["url"],
            )
        )
    return tuple(result)


def import_fy23(db: Database, source: str) -> tuple[Paragraph, ...]:
    parts = extract_fy23(source)
    register_version(db, version=1, published_at=ACCEPTED, url=URL, parts=parts)
    return load_version(db, 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare or check the separate NVDA demo database")
    parser.add_argument("--source", type=Path, help="UTF-8 SEC filing text, not HTML")
    args = parser.parse_args()
    if not args.source and not DEMO_PATH.is_file():
        parser.error("Provide --source for the first import")
    db = Database(DEMO_PATH, demo=True)
    if args.source:
        parts = import_fy23(db, args.source.read_text(encoding="utf-8-sig"))
    else:
        parts = load_version(db, 1)
    for section in ("Item 1", "Item 1A"):
        print(section, sum(p.section == section for p in parts))
    print(
        "Export license reference:",
        [p.part_id for p in parts if p.section == "Item 1A" and "A100" in p.text and "H100" in p.text],
    )


if __name__ == "__main__":
    main()
