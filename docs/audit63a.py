"""Reopen an isolated 6.3-A replay. Compare actual inputs to both stored snapshots."""

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.db import Database
from app.filing_index import FilingIndex
from app.revision_trial import check


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path, sql, args=()):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        require(
            db.execute("pragma integrity_check").fetchall() == [("ok",)], "integrity"
        )
        return db.execute(sql, args).fetchall()


def audit(folder):
    report = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    require(report["status"] == "ok" and report["synthetic_amendment"], "incomplete")
    db = folder / "replay.sqlite3"
    side = folder / "replay.sqlite3.filings"
    items = read(
        db,
        "SELECT doc_id,document_version,published_at,content_hash FROM company_documents ORDER BY document_version",
    )
    require(
        len(items) == 2 and items[0][0] == items[1][0] and items[0][2] < items[1][2],
        "timeline",
    )
    texts = []
    for i, (_, version, _, digest) in enumerate(items, 1):
        data = (side / (digest + ".json")).read_bytes()
        require(i == version and hashlib.sha256(data).hexdigest() == digest, "snapshot")
        texts.append(
            [hashlib.sha256(t.encode()).hexdigest() for _, t in json.loads(data)]
        )
    old, new = map(set, texts)
    require(
        len(new - old) == len(old - new) == 2 and len(texts[0]) == len(texts[1]), "diff"
    )
    calls = report["calls"]
    require(
        all(c["status"] == "ok" and len(c["hashes"]) == c["inputs"] for c in calls),
        "request",
    )
    for task, want, group in [
        ("original", old, calls[:-1]),
        ("synthetic_amendment", new - old, calls[-1:]),
    ]:
        require(
            all(c["task"] == task for c in group)
            and Counter(h for c in group for h in c["hashes"]) == Counter(want),
            task,
        )
    result = {}
    with closing(
        FilingIndex(Database(db), model=report["model"], dimension=report["dim"])
    ) as index:
        check(index, side / "tracking" / "AAPL.json", result)
    require(all(v == report[k] for k, v in result.items()), "reopen")
    require(result["reused"] == sum(h in old for h in texts[1]), "reused")
    result.update(
        live=report["live"],
        original_unique=len(old),
        added_unique=len(new - old),
        requests=len(calls),
    )
    if report["live"]:
        rows = read(
            folder.parents[2] / "news.sqlite3",
            "SELECT model,task,outcome,elapsed_ms FROM model_calls WHERE started_at>=? AND started_at<=? ORDER BY id",
            (report["utc"], report["end"]),
        )
        require(
            len(rows) == len(calls)
            and all(row[:3] == (report["model"], "embed", "ok") for row in rows),
            "concurrent or inconsistent ledger",
        )
        result.update(ledger_ms=sum(r[3] for r in rows), delta_ms=rows[-1][3])
    return result


def check_years(home):
    """Two retained snapshots of real 10-Ks. Simulated embedding only, no live discovery."""
    from tempfile import TemporaryDirectory

    from app.annual_parts import extract
    from app.annual_sync import process, publish
    from app.db import time_of
    from app.sec_annual import record
    from app.sec_watch import observe

    sec = home / "sec"
    first = json.loads((home / "first.json").read_text(encoding="utf-8"))["companies"]
    last = json.loads((sec / "manifest.json").read_text(encoding="utf-8"))["companies"]
    results = {}

    def fake(texts):
        return [list(hashlib.sha256(t.encode()).digest()) for t in texts]

    def forbidden(_):
        raise ValueError("unexpected download or embedding")

    with TemporaryDirectory(dir=home, ignore_cleanup_errors=True) as tmp:
        db = Database(Path(tmp) / "years.sqlite3")
        for key in ("AMD", "TSLA"):
            base, latest = first[key], last[key]
            require(base["period"] < latest["period"], "need older baseline")
            original = (sec / (base["sha256"] + ".htm")).read_bytes()
            require(
                hashlib.sha256(original).hexdigest() == base["sha256"], "baseline hash"
            )
            with db.transaction(write=True) as c:
                c.execute(
                    "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES(?,?,?,?)",
                    (key.lower(), key, key, key),
                )
            raw = (sec / (latest["sha256"] + ".htm")).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == latest["sha256"], "source hash")
            texts = [t for _, t in extract(raw, latest)]
            previous = {t for _, t in extract(original, base)}
            want = set(texts) - previous
            rows = [
                dict(
                    {
                        k: v[k]
                        for k in (
                            "ticker",
                            "cik",
                            "number",
                            "accepted",
                            "period",
                            "name",
                            "url",
                        )
                    },
                    form="10-K",
                )
                for v in (base, latest)
            ]
            state, _ = observe(key, rows[:1], base, {}, time_of())
            parts = publish(db, key, state["entries"][base["number"]], original)
            state, added = observe(key, rows, base, state, time_of())
            require(added == [latest["number"]], "new original")
            path = Path(tmp) / "years.sqlite3.filings" / "tracking" / (key + ".json")
            record(path, state)
            calls = []

            def send(batch, calls=calls):
                calls.append(batch)
                return fake(batch)

            def fetch(url, target=latest["url"], content=raw):
                require(url == target, "unexpected URL")
                return content

            with closing(FilingIndex(db, model="simulation", dimension=32)) as idx:
                idx.index_version(
                    key.lower(),
                    parts[0].document_id,
                    1,
                    embed=forbidden,
                    embed_batch=fake,
                )
                process(idx, key, path, fetch, send)
            with closing(FilingIndex(db, model="simulation", dimension=32)) as idx:
                process(idx, key, path, forbidden, forbidden)
                for item in [base, latest]:
                    hits = idx.search(
                        [1.0] * 32, company_id=key.lower(), event_at=item["accepted"]
                    )
                    require(
                        hits
                        and all(
                            p.url == item["url"] and p.document_version == 1
                            for p in hits
                        ),
                        "wrong year",
                    )
            require(
                Counter(t for batch in calls for t in batch) == Counter(want),
                "changed texts",
            )
            results[key] = {
                "periods": [base["period"], latest["period"]],
                "before": len(parts),
                "after": len(texts),
                "shared": sum(t in previous for t in texts),
                "novel": len(want),
                "simulated_batches": len(calls),
            }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--years", action="store_true", help="Use retained first.json and sec folder"
    )
    args = parser.parse_args()
    print(
        json.dumps(
            (check_years if args.years else audit)(args.folder.resolve()), indent=2
        )
    )
