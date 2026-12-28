"""Verify both completed experiments with local ledger, archived articles and read-only API requests."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import functools
import operator

from app.annual_setup import GENERATOR, MODEL
from app.db import LIVE, Database, time_of
from app.main import create_app
from app.match_store import visible_match
from app.recheck65 import BASE, EXPECTED, SOURCE, decisions, saved


def require(ok, label):
    if not ok:
        raise ValueError(label)


def load(folder):
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    require(
        report["status"] == "measured"
        and report["source"] == SOURCE
        and report["fingerprint"] == EXPECTED,
        "scope",
    )
    version = report["version"]
    expected = (
        ["embed", "generate"] * 3
        + functools.reduce(
            operator.iadd, (["embed"] + ["generate"] * n for n in (6, 6, 6, 4)), []
        )
        + ["generate"]
        if version == 8
        else ["generate"] * 12
    )
    ids = report["ids"]
    require(len(set(ids)) == len(ids) == len(expected), "attempts")
    with closing(sqlite3.connect(LIVE.as_uri() + "?mode=ro", uri=True)) as ledger:
        rows = [
            ledger.execute(
                "select id,task,model,outcome,started_at,elapsed_ms from model_calls where request_id=?",
                (i,),
            ).fetchone()
            for i in ids
        ]
    require(all(rows) and [r[1] for r in rows] == expected, "request order")
    require(
        all(
            r[2] == (MODEL if r[1] == "embed" else GENERATOR)
            and r[3] == "ok"
            and report["start"] <= r[4] <= report["end"]
            for r in rows
        ),
        "ledger",
    )
    print(
        "v",
        version,
        "requests",
        len(ids),
        "ids",
        rows[0][0],
        rows[-1][0],
        "elapsed_ms",
        sum(r[5] for r in rows),
    )
    return report


def checked(folder):
    path = folder / "trial.sqlite3"
    require(path.is_file(), "missing trial")
    db = Database(path)
    with db.transaction() as c:
        require(
            c.execute("pragma integrity_check").fetchone()[0] == "ok"
            and not c.execute("pragma foreign_key_check").fetchall(),
            "integrity",
        )
        require(not c.execute("select 1 from model_calls").fetchone(), "shadow ledger")
    require(len(saved(db)) == 12, "unchanged inputs")
    return db


def candidate_sets(r):
    result = {}
    for item in r["rounds"]:
        for pair in item["pairs"]:
            ids = [tuple(row) for row in pair["ids"]]
            key = item["article"], pair["company"]
            require(
                key not in result and len(ids) == len(set(ids)) == 5,
                "duplicate or missing candidates",
            )
            result[key] = ids
    expected = {(a, t) for a in (1, 82, 88, 89) for t in ("msft", "nvda", "amzn")} - {
        (89, "msft")
    }
    require(set(result) == expected, "date cutoff")
    return result


def audit(folder):
    b = load(folder)
    require(b["version"] == 9 and b["reference"] == "20261227T051224054833Z", "replay")
    original = folder.parent / b["reference"]
    a = load(original)
    require(a["version"] == 8 and set(a["ids"]).isdisjoint(b["ids"]), "reference")
    baseline = checked(BASE)
    selected = checked(original / "selected")
    snapshots = saved(baseline)
    after = saved(selected)
    require(
        {k for k in snapshots if after[k] != snapshots[k]} == {2, 3, 11},
        "recovery isolation",
    )
    require(all(after[k][4] in ("held", "done") for k in (2, 3, 11)), "failed recovery")
    require(a["baseline"] == b["baseline"] == decisions(baseline), "baseline")
    compare = checked(original / "paired")
    db = checked(folder / "paired")
    require(
        a["final"] == decisions(compare) and b["final"] == decisions(db),
        "decision snapshots",
    )
    candidates = candidate_sets(a)
    require(candidates == candidate_sets(b), "candidate identity/order")
    require(
        b["positive"]
        == {
            "state": "done",
            "relation": "indirect",
            "parts": ["business-30"],
            "codes": [],
        },
        "positive",
    )
    actual = {(aid, co): rel or state for aid, co, state, rel, _ in b["final"]}
    require(len(actual) == 12 and "failed" not in actual.values(), "valid judgments")
    require(actual[89, "msft"] == "pending", "future-only")
    require(
        all(
            actual[key] == "direct" for key in [(88, "msft"), (1, "msft"), (1, "nvda")]
        ),
        "direct regression",
    )
    require(
        all(
            actual[key] in ("held", "unrelated")
            for key in [(82, "msft"), (82, "nvda"), (1, "amzn")]
        ),
        "weak indirect",
    )
    require(
        all(row["code"] == "model_abstained" for row in b["diagnostics"]),
        "unexpected diagnostic",
    )
    found = set()
    with TestClient(create_app(db)) as api:
        require(len(api.get("/events").json()["past"]) == 4, "general cards")
        for ticker in ("MSFT", "NVDA", "AMZN"):
            data = api.get("/briefings", params={"tickers": ticker}).json()
            for card in data["items"]:
                (match,) = card["matches"]
                eid, rev = card["event_id"], card["revision"]
                require(match["ticker"] == ticker and rev == 1, "selection")
                article, filing = match["evidence"]
                key = article["article_id"], ticker.lower()
                v = visible_match(db, eid, rev, key[1])
                require(
                    v
                    and v.article.article_id == key[0]
                    and v.article.url == article["url"],
                    "news",
                )
                require(
                    actual[key] == match["relation"]
                    and time_of(v.primary.published_at)
                    <= time_of(v.article.published_at),
                    "date",
                )
                ref = (
                    filing["document_id"],
                    filing["document_version"],
                    filing["part_id"],
                )
                require(
                    ref in candidates[key]
                    and ref
                    == (
                        v.primary.document_id,
                        v.primary.document_version,
                        v.primary.part_id,
                    ),
                    "citation",
                )
                require(key not in found, "duplicate")
                found.add(key)
            print(ticker, len(data["items"]), data["analysis_status"])
    require(
        found == {k for k, v in actual.items() if v in ("direct", "indirect")},
        "visible rows",
    )
    print("Verified", dict(Counter(actual.values())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    audit(p.parse_args().folder.resolve())
