"""Isolated original 10-K replay + a synthetic amendment. Never a service import."""

import argparse
import hashlib
import html
import json
import math
import random
from contextlib import closing
from datetime import timedelta
from itertools import batched

from .annual_parts import extract
from .annual_setup import BATCH, DIM, MODEL, expected, live_client
from .annual_sync import process
from .company_knowledge import load_version
from .db import Database, stamp, time_of
from .filing_index import FilingIndex, _id
from .rngd_experiment import timer
from .sec_annual import HOME, NAMES, Problem, record, url_for
from .sec_watch import observe


def require(condition):
    if not condition:
        raise Problem("replay_mismatch")


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def fixture(base, raw):
    require(hashlib.sha256(raw).hexdigest() == base["sha256"])
    original = extract(raw, base)
    require(len(original) > 8 and all(section == "Item 1" for section, _ in original[:6]))
    rows = list(original)
    rows[1] = (
        "Item 1",
        "Synthetic test only. Updated text for an offline revision and vector reuse check.",
    )
    rows[2], rows[3] = rows[3], rows[2]
    rows[4] = (
        "Item 1",
        "Synthetic test only. Newly inserted paragraph without any statement about the issuer.",
    )
    body = [
        '<html><ix:header><ix:nonNumeric name="dei:EntityCentralIndexKey">320193</ix:nonNumeric>',
        '<ix:nonNumeric name="dei:DocumentType">10-K/A</ix:nonNumeric></ix:header>',
        '<ix:nonNumeric name="dei:TradingSymbol">AAPL</ix:nonNumeric>',
    ]
    for section, title in [("Item 1", "Business"), ("Item 1A", "Risk Factors")]:
        body.append(f"<p>{section}. {title}</p>")
        body.extend(f"<p>{html.escape(text)}</p>" for name, text in rows if section == name)
    body.append("<p>Item 1B. Unresolved Staff Comments</p></html>")
    amended = "".join(body).encode()
    require(extract(amended, base, form="10-K/A") == tuple(rows))
    source = {k: base[k] for k in ("ticker", "cik", "period", "number", "accepted", "name", "url")}
    source["form"] = "10-K"
    change = dict(
        source,
        form="10-K/A",
        number="0000000000-00-000001",
        name="synthetic-test.htm",
        accepted=stamp(time_of(base["accepted"]) + timedelta(seconds=1)),
    )
    change["url"] = url_for("AAPL", change["number"], change["name"])
    return original, rows, source, change, amended


def plan(parts, old=()):
    seen = {t for _, t in old}
    groups = []
    for group in batched(parts, BATCH):
        texts = list(dict.fromkeys(text for _, text in group if text not in seen))
        if texts:
            groups.append([fingerprint(t) for t in texts])
            seen.update(texts)
    return groups


def check(index, path, report):
    state = json.loads(path.read_text(encoding="utf-8"))
    first, second = sorted(state["entries"].values(), key=lambda r: r["accepted"])
    doc = first["doc_id"]

    def never(_):
        raise Problem("unexpected_request")

    process(index, "AAPL", path, never, never)
    versions = []
    for version, entry in enumerate((first, second), 1):
        parts = load_version(index.db, version, company_id="aapl", document_id=doc)
        require(expected(index, parts, True) == 0 and all(p.url == entry["url"] for p in parts))
        versions.append(parts)
    old, new = versions
    require(index.collection.count() == len(old) + len(new))
    vectors = index.collection.get(ids=[_id(p) for p in old + new], include=["embeddings"])
    by_id = dict(zip(vectors["ids"], vectors["embeddings"], strict=True))
    reused = {p.text: by_id[_id(p)] for p in old}
    shared = [p for p in new if p.text in reused]
    require(all(math.dist(by_id[_id(p)], reused[p.text]) < 1e-5 for p in shared))
    for i in (1, 4):
        require(old[i].text not in {p.text for p in new})
        v = by_id[_id(old[i])].tolist()
        historical = index.search(v, company_id="aapl", event_at=first["accepted"])
        latest = index.search(v, company_id="aapl", event_at=second["accepted"])
        require(old[i] in historical and all(p.document_version == 1 for p in historical))
        require(latest and all(p.document_version == 2 and p.text != old[i].text for p in latest))
        require(
            new[i]
            in index.search(by_id[_id(new[i])].tolist(), company_id="aapl", event_at=second["accepted"])
        )
    report.update(
        reused=len(shared),
        delta=second["delta"],
        rows=index.collection.count(),
        historical=True,
        removed_from_latest=True,
        replay_inputs=0,
    )


def run(folder, live):
    base = json.loads((HOME / "sec" / "manifest.json").read_text(encoding="utf-8"))["companies"]["AAPL"]
    raw = (HOME / "sec" / (base["sha256"] + ".htm")).read_bytes()
    original, rows, source, change, amended = fixture(base, raw)
    plans = [plan(original), plan(rows, original)]
    count = sum(map(len, plans))
    require(count <= 11 and [len(x) for x in plans[1]] == [2])
    print("Original and synthetic amendment only. Max requests:", count, flush=True)
    db = Database(folder / "replay.sqlite3")
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES('aapl','AAPL',?,?)",
            NAMES["AAPL"][:2],
        )
    path = folder / "replay.sqlite3.filings" / "tracking" / "AAPL.json"
    output = folder / "result.json"
    model, dim = (MODEL, DIM) if live else ("simulation", 32)
    client = live_client() if live else None
    report = {
        "status": "incomplete",
        "utc": stamp(),
        "live": live,
        "synthetic_amendment": True,
        "model": model,
        "dim": dim,
        "calls": [],
        "plan": plans,
    }
    timed = timer(report["calls"])

    def invoke(inputs):
        if client:
            return client.embed_batch(inputs)
        return [random.Random(t).sample(range(-500, 500), 32) for t in inputs]

    def send(inputs):
        hashes = [fingerprint(t) for t in inputs]
        step = len(report["calls"])
        require(step < count and hashes == (plans[0] + plans[1])[step])
        try:
            return timed("original" if step < len(plans[0]) else "synthetic_amendment", invoke, inputs)
        finally:
            report["calls"][-1]["hashes"] = hashes
            record(output, report)

    def fetch(url):
        return {source["url"]: raw, change["url"]: amended}[url]

    try:
        with closing(FilingIndex(db, model=model, dimension=dim)) as index:
            state, _ = observe("AAPL", [source], base, {}, time_of())
            # Start with a genuinely empty replay DB, unlike a watcher after bootstrap.
            state["entries"][source["number"]]["state"] = "pending"
            record(path, state)
            process(index, "AAPL", path, fetch, send)
            state = json.loads(path.read_text(encoding="utf-8"))
            state, added = observe("AAPL", [source, change], base, state, time_of())
            require(added == [change["number"]])
            record(path, state)
            process(index, "AAPL", path, fetch, send)
            state = json.loads(path.read_text(encoding="utf-8"))
            state, added = observe("AAPL", [source, change], base, state, time_of())
            require(not added and len(report["calls"]) == count)
            record(path, state)
            check(index, path, report)
        report["status"] = "ok"
    finally:
        report["end"] = stamp()
        record(output, report)
        print(output, report["status"], len(report["calls"]), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    run(HOME / "revision-trials" / time_of().strftime("%Y%m%dT%H%M%S%fZ"), args.live)
