"""Reopen the completed 6.4 experiment and compare the original 6.3 report without API calls."""

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.annual_setup import DIM, MODEL, QUERIES
from app.company_knowledge import load_version
from app.db import Database
from app.filing_index import FilingIndex, _id
from app.index_repair import inspect


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(folder, base):
    reference = read(base)
    report = read(folder / "result.json")
    one, two = [read(folder / (s + ".json")) for s in ("first", "second")]
    require(
        reference["status"] == report["status"] == "ok" and report["live"], "incomplete"
    )
    require(
        report["model"] == reference["model"] == MODEL
        and report["dimension"] == reference["dimension"] == DIM,
        "configuration",
    )
    require(
        set(report["hits"]) == set(QUERIES) == set(reference["companies"]), "issuer set"
    )
    require(
        one["stop"] == "round_budget"
        and one["inputs"] == 16
        and one["successful"] == 1,
        "first",
    )
    require(
        two["status"] == "ready" and two["inputs"] == 1 and two["successful"] == 1,
        "second",
    )
    require(one["rows"][0]["done"] == 154 and two["rows"][0]["done"] == 155, "progress")
    calls = report["calls"]
    require([c["task"] for c in calls] == ["repair", "repair", *QUERIES], "tasks")
    require(
        [c["inputs"] for c in calls] == [16, 1] + [1] * 10
        and all(c["status"] == "ok" for c in calls),
        "calls",
    )
    require(report["restart_inputs"] == 0 and report["unchanged"] == 2433, "healthy")
    ledger = folder.parents[2] / "news.sqlite3"
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT task,model,outcome,elapsed_ms FROM model_calls WHERE started_at BETWEEN ? AND ? ORDER BY id",
            (report["utc"], report["end"]),
        ).fetchall()
        require(
            len(rows) == 12 and all(r[:3] == ("embed", MODEL, "ok") for r in rows),
            "ledger or concurrent calls",
        )
    target = folder / "trial.sqlite3"
    require(
        target.is_file()
        and (folder / "trial.knowledge.chroma" / "chroma.sqlite3").is_file(),
        "trial missing",
    )
    db = Database(target)
    with db.transaction() as c:
        require(
            c.execute("pragma integrity_check").fetchone()[0] == "ok"
            and not c.execute("pragma foreign_key_check").fetchall(),
            "sqlite",
        )
    matched = 0
    allowed = set()
    with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index:
        state = inspect(index)
        require(
            len(state) == 10
            and all(r["state"] == "ready" and not r["max_calls"] for r in state),
            "index",
        )
        for ticker, query in QUERIES.items():
            prior = reference["companies"][ticker]
            require(prior["query"] == query, "changed probe")
            parts = load_version(
                db, 1, company_id=ticker.lower(), document_id=prior["doc"]
            )
            require(
                len(parts) == prior["verified"]
                and all(p.published_at == prior["accepted"] for p in parts),
                "version",
            )
            allowed.update(_id(p) for p in parts)
            ids = report["hits"][ticker]
            require(
                len(set(ids)) == 5 and set(ids) <= {p.part_id for p in parts},
                "foreign hit",
            )
            matched += sum(
                [prior["doc"], pid] == hit
                for pid, hit in zip(ids, prior["hits"], strict=True)
            )
            if ticker == "AAPL":
                counts = Counter(p.text for p in parts)
                target_texts = [p.text for p in parts if counts[p.text] == 1][:17]
                want = [hashlib.sha256(t.encode()).hexdigest() for t in target_texts]
                require(
                    calls[0]["hashes"] == want[:16] and calls[1]["hashes"] == want[16:],
                    "unexpected input",
                )
        require(
            set(index.collection.get(include=[])["ids"]) == allowed
            and len(allowed) == 2450,
            "extraneous rows",
        )
    return {
        "rows": len(allowed),
        "matched_at_rank": matched,
        "requests": len(rows),
        "repair_ms": sum(r[3] for r in rows[:2]),
        "query_ms": sum(r[3] for r in rows[2:]),
        "wall_seconds": (
            datetime.fromisoformat(report["end"])
            - datetime.fromisoformat(report["utc"])
        ).total_seconds(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("baseline", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.trial.resolve(), args.baseline.resolve()), indent=2))
