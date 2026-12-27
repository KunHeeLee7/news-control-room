"""Apply a durable per-issuer queue. One writer per database and Chroma folder."""

import hashlib
import json
import time
from collections import defaultdict
from contextlib import closing

import httpx

from . import company_knowledge as ck
from .annual_parts import extract
from .annual_setup import BATCH, DIM, MODEL, expected, live_client, no_call
from .db import LIVE, Database, stamp, time_of
from .filing_index import FilingIndex
from .rngd import RngdError
from .sec_annual import COMPANIES, Problem, download, record, save, url_for


def delta(old, parts):
    """Report position changes separately from unique text that needs a vector."""
    previous = defaultdict(list)
    for p in old:
        previous[(p.section, p.text)].append(p.part_id)
    diff = {"unchanged": 0, "moved": 0, "added_or_edited": 0}
    for p in parts:
        ids = previous.get((p.section, p.text))
        if not ids:
            diff["added_or_edited"] += 1
        elif p.part_id in ids:
            ids.remove(p.part_id)
            diff["unchanged"] += 1
        else:
            ids.pop()
            diff["moved"] += 1
    diff["removed_or_replaced"] = sum(map(len, previous.values()))
    diff["novel_texts"] = len({p.text for p in parts} - {p.text for p in old})
    return diff


def validate(key, r):
    if (
        r["ticker"] != key
        or r["cik"] != COMPANIES[key]
        or r["url"] != url_for(key, r["number"], r["name"])
        or r["doc_id"] != key.lower() + "-" + r["original"]
        or time_of(r["accepted"]) > time_of()
        or r["form"] not in ("10-K", "10-K/A")
        or (r["form"] == "10-K") != (r["number"] == r["original"])
    ):
        raise Problem("identity")


def publish(db, key, r, raw):
    validate(key, r)
    try:
        parts = extract(raw, r, form=r["form"])
    except Problem as exc:
        if r["form"] == "10-K/A":
            raise Problem("review_partial_amendment") from exc
        raise
    body = ck._encode(parts)
    digest = hashlib.sha256(body).hexdigest()
    company = key.lower()
    doc = r["doc_id"]
    with db.transaction(write=True) as c:
        co = c.execute("SELECT ticker FROM companies WHERE company_id=?", (company,)).fetchone()
        if not co or co[0] != key:
            raise Problem("company_missing")
        rows = c.execute(
            "SELECT document_version,url,published_at,content_hash FROM company_documents WHERE doc_id=? AND company_id=? ORDER BY document_version",
            (doc, company),
        ).fetchall()
        prev = next((v for v in rows if v["url"] == r["url"]), None)
        if prev:
            if prev["content_hash"] != digest or prev["published_at"] != r["accepted"]:
                raise Problem("conflicting_accession")
            version = prev["document_version"]
        else:
            if r["form"] == "10-K/A":
                if not rows or r["accepted"] <= rows[-1]["published_at"]:
                    raise Problem("out_of_order_amendment")
            elif rows:
                raise Problem("duplicate_original")
            version = len(rows) + 1
            c.execute(
                "INSERT INTO company_documents(doc_id,document_version,company_id,url,published_at,content_hash) VALUES(?,?,?,?,?,?)",
                (doc, version, company, r["url"], r["accepted"], digest),
            )
        ck._store(ck._snapshot(db, digest), body)
    return ck.load_version(db, version, company_id=company, document_id=doc)


def process(index, key, path, fetch, embed):
    state = json.loads(path.read_text(encoding="utf-8"))
    rows = sorted(state["entries"].values(), key=lambda x: (x["accepted"], x["form"], x["number"]))
    blocked = set()
    for row in rows:
        if row["state"] != "pending" or row["period"] in blocked:
            continue
        validate(key, row)
        old = [x for x in rows if x["state"] in ("baseline", "ready") and x["period"] < row["period"]]
        reuse = None
        if old and row["form"] == "10-K":
            last = max(old, key=lambda x: (x["period"], x["accepted"]))
            reuse = (last["doc_id"], last.get("version", 1))
        if row.get("raw_hash"):
            digest = row["raw_hash"]
            if len(digest) != 64 or set(digest) - set("0123456789abcdef"):
                raise Problem("bad_hash")
            raw = (path.parent / (digest + ".htm")).read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise Problem("bad_hash")
        else:
            raw = fetch(row["url"])
            digest = hashlib.sha256(raw).hexdigest()
            save(path.parent / (digest + ".htm"), raw)
            row["raw_hash"] = digest
            record(path, state)
        try:
            parts = publish(index.db, key, row, raw)
        except Problem as exc:
            if str(exc) != "review_partial_amendment":
                raise
            # A partial amendment must not hide a later independent annual filing.
            blocked.add(row["period"])
            row["reason"] = str(exc)
            record(path, state)
            continue
        row.pop("reason", None)
        version = parts[0].document_version
        row["version"] = version
        doc = row["doc_id"]
        prior = (doc, version - 1) if version > 1 else reuse
        before = (
            ck.load_version(index.db, prior[1], company_id=key.lower(), document_id=prior[0])
            if prior
            else ()
        )
        row["delta"] = delta(before, parts)
        row["parts"] = len(parts)
        record(path, state)

        def send(texts, item=row):
            vectors = embed(texts)
            item["inputs"] = item.get("inputs", 0) + len(texts)
            item["batches"] = item.get("batches", 0) + 1
            record(path, state)
            return vectors

        added = index.index_version(
            key.lower(),
            doc,
            version,
            embed=no_call,
            embed_batch=send,
            batch_size=BATCH,
            reuse_from=reuse,
        )
        if expected(index, parts, True):
            raise Problem("partial_index")
        row.update(state="ready", last_written=added, indexed_at=stamp())
        record(path, state)
    if blocked:
        raise Problem("review_partial_amendment")
    return {r["number"]: r["state"] for r in rows}


def apply_scan(home, folder, report, client, *, service=False, model=None):
    db = Database(LIVE if service else home / "trial.sqlite3")
    remaining = 200

    def fetch(url):
        time.sleep(1)
        return download(client, url)

    def embed(texts):
        nonlocal remaining, model
        if remaining <= 0:
            raise Problem("round_budget")
        if model is None:
            model = live_client(service=True) if service else live_client()
        remaining -= 1
        return model.embed_batch(texts)

    with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index:
        for key, row in report["results"].items():
            if row["status"] != "ok" or not row["pending"]:
                continue
            try:
                row["processed"] = process(index, key, folder / (key + ".json"), fetch, embed)
                row["pending"] = []
            except (Problem, httpx.HTTPError, RngdError, ValueError, LookupError, OSError) as exc:
                code = str(exc) if isinstance(exc, (Problem, RngdError)) else type(exc).__name__
                row["status"] = code
                progress = folder / (key + ".json")
                if progress.is_file():
                    entries = json.loads(progress.read_text(encoding="utf-8"))["entries"]
                    row["pending"] = [n for n, r in entries.items() if r["state"] == "pending"]
                if code in ("http_403", "http_429", "http_503", "round_budget") or isinstance(
                    exc, RngdError
                ):
                    report["stopped"] = True
                    break
    report["attempts"] = 200 - remaining
    return model
