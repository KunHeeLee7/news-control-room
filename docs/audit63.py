"""Audit a clean annual trial and its separate restart report, without a model or Chroma writes."""

import argparse
import hashlib
import html
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from itertools import batched
from pathlib import Path


def require(test, message):
    if not test:
        raise ValueError(message)


def normalize(text):
    return re.sub(r"[\s\u200b\xad]+", "", text).lower()


def check_text(raw, target):
    """Distinguish continuous text from joins across omitted numeric cells/page furniture."""
    if target in raw:
        return "continuous"
    for pos in re.finditer(re.escape(target[:6]), raw):
        offset = pos.start()
        for char in target:
            if raw[offset : offset + 1] != char:
                gap = re.match(
                    r"(?:\d{1,3}tableofcontents|\d{2})", raw[offset : offset + 32]
                )
                if not gap:
                    break
                offset += gap.end()
            if raw[offset : offset + 1] != char:
                break
            offset += 1
        else:
            return "joined"
    raise ValueError("Unverified source fragment")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(run, restart):
    home = run.parent
    live = read(run)
    after = read(restart)
    require(
        restart.parent == home
        and live["mode"] in ("index", "run")
        and after["mode"] == "verify",
        "Wrong reports",
    )
    require(
        live["status"] == after["status"] == "ok"
        and not after["calls"]
        and after["utc"] > live["utc"],
        "Restart",
    )
    require(
        live["scope"] == after["scope"] == "trial"
        and live["dimension"] == after["dimension"] == 4096,
        "Wrong trial",
    )
    manifest = read(home / "sec/manifest.json")["companies"]
    require(
        len(manifest) == 10
        and manifest.keys() == live["companies"].keys() == after["companies"].keys(),
        "Company set",
    )
    counts = Counter()
    plan = []

    def readonly(path):
        return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))

    with readonly(home / "trial.sqlite3") as db:
        require(
            db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and not db.execute("PRAGMA foreign_key_check").fetchall(),
            "Database",
        )
        for table, n in (("articles", 0), ("companies", 10), ("company_documents", 10)):
            require(
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == n, table
            )
        for key, info in live["companies"].items():
            source = manifest[key]
            second = after["companies"][key]
            row = db.execute(
                """SELECT d.content_hash,d.url,d.published_at FROM company_documents d
                JOIN companies c ON d.company_id=c.company_id WHERE d.doc_id=? AND d.document_version=1 AND c.ticker=?""",
                (info["doc"], key),
            ).fetchone()
            require(
                row and row[1:] == (source["url"], source["accepted"]),
                "Source reference",
            )
            require(
                info["doc"] == second["doc"]
                and info["added"]
                == info["verified"]
                == second["verified"]
                == info["count"],
                "Filing count",
            )
            require(
                info["before"] == second["before"] == second["reindexed"] == 0,
                "Time filter or reuse",
            )
            sha = source["sha256"]
            require(
                re.fullmatch("[0-9a-f]{64}", sha)
                and re.fullmatch("[0-9a-f]{64}", row[0]),
                "Digest format",
            )
            raw = (home / "sec" / (sha + ".htm")).read_bytes()
            snapshot = (
                home / "trial.sqlite3.filings" / (row[0] + ".json")
            ).read_bytes()
            require(
                hashlib.sha256(raw).hexdigest() == sha == info["raw_sha256"]
                and hashlib.sha256(snapshot).hexdigest() == row[0],
                "Hash",
            )
            text = normalize(
                html.unescape(re.sub("<[^>]*>", "", raw.decode("utf-8-sig")))
            )
            parts = json.loads(snapshot)
            labels = {}
            section = Counter()
            for item, body in parts:
                section[item] += 1
                ident = (
                    "business" if item == "Item 1" else "risk"
                ) + f"-{section[item]:02d}"
                labels[ident] = check_text(text, normalize(body))
                counts[labels[ident]] += 1
            require(
                section == {"Item 1": info["business"], "Item 1A": info["risk"]},
                "Sections",
            )
            require(
                len(info["hits"]) == 5 and len({part for _, part in info["hits"]}) == 5,
                "Hits",
            )
            for doc, part in info["hits"]:
                require(doc == info["doc"] and part in labels, "Citation")
                counts["hits_" + labels[part]] += 1
            seen = set()
            for batch in batched(parts, live["batch"]):
                new = {t for _, t in batch} - seen
                if new:
                    plan.append((key, "paragraphs", len(new)))
                    counts["unique_inputs"] += len(new)
                    seen.update(new)
            plan.append((key, "query", 1))
    require(
        counts["continuous"] + counts["joined"]
        == live["index_rows"]
        == after["index_rows"],
        "Index count",
    )
    require(
        plan
        == [
            (c["ticker"], c["task"], c["inputs"])
            for c in live["calls"]
            if c["status"] == "ok"
        ]
        and len(plan) == len(live["calls"]),
        "Call plan",
    )
    end = datetime.fromisoformat(live["utc"]) + timedelta(
        milliseconds=live["elapsed_ms"]
    )
    with readonly(home.parent / "news.sqlite3") as db:
        rows = db.execute(
            """SELECT model,task,outcome,elapsed_ms FROM model_calls
        WHERE started_at>=? AND started_at<=? ORDER BY id""",
            (live["utc"], end.strftime("%Y-%m-%dT%H:%M:%S.%fZ")),
        ).fetchall()
        require(
            len(rows) == len(plan)
            and all(r[:3] == (live["model"], "embed", "ok") for r in rows),
            "Concurrent or inconsistent ledger",
        )
    counts.update(requests=len(rows), ledger_ms=sum(r[3] for r in rows))
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("restart", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.restart), indent=2))
