"""Audit the archived 6.5-A experiment. No model calls or reclassification."""

import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.annual_setup import GENERATOR, MODEL
from app.budget_probe import BASE, CASES
from app.company_knowledge import load_version
from app.db import LIVE, Database, time_of
from app.main import create_app
from app.match_store import visible_match
from app.recheck65 import BASE as ORIGINAL
from app.recheck65 import EXPECTED, decisions, fingerprint


def check(ok, label):
    if not ok:
        raise ValueError(label)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit():
    data = load(BASE / "report.json")
    original = load(ORIGINAL / "report.json")
    prior = load(LIVE.parent / "check63" / "report-20261227T032510543463Z.json")
    check(
        data["mode"] == "live" and data["version"] == 9 and prior["status"] == "ok",
        "inputs",
    )
    with closing(sqlite3.connect(LIVE.as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        ledger = {r["request_id"]: r for r in con.execute("select * from model_calls")}
    checked = set()

    def receipts(ids, tasks, start, end):
        total = 0
        for rid, task in zip(ids, tasks, strict=True):
            r = ledger[rid]
            check(
                rid not in checked
                and r["task"] == task
                and r["outcome"] == "ok"
                and r["model"] == (MODEL if task.endswith("embed") else GENERATOR)
                and start <= time_of(r["started_at"]) < end
                and r["elapsed_ms"] is not None,
                "ledger",
            )
            total += r["elapsed_ms"]
            checked.add(rid)
        print(len(ids), total, "ms", dict(Counter(tasks)))

    start = time_of(prior["utc"])
    end = start + timedelta(milliseconds=prior["elapsed_ms"])
    setup = [
        rid for rid, r in ledger.items() if start <= time_of(r["started_at"]) < end
    ]
    receipts(setup, ["embed"] * 169, start, end)
    check(
        len(prior["calls"]) == 169 and all(x["status"] == "ok" for x in prior["calls"]),
        "bootstrap",
    )
    db = Database(BASE / "trial.sqlite3")
    for ticker, row in prior["companies"].items():
        calls = [x for x in prior["calls"] if x["ticker"] == ticker]
        restart = data["restart"][ticker.lower()]
        check(
            row["count"] == row["added"] == restart["verified"]
            and len(
                {
                    p.text
                    for p in load_version(
                        db, 1, company_id=ticker.lower(), document_id=row["doc"]
                    )
                }
            )
            == sum(x["inputs"] for x in calls[:-1])
            and row["before"] == restart["reindexed"] == 0
            and calls[-1]["task"] == "query"
            and all(
                x["task"] == "paragraphs" and 1 <= x["inputs"] <= 16 for x in calls[:-1]
            ),
            ticker,
        )
        print(
            ticker,
            len(calls),
            dict(
                Counter(r[3] or r[2] for r in data["pairs"] if r[1] == ticker.lower())
            ),
        )
    receipts(
        original["requests"],
        ["generate", "generate", "embed", "generate", "generate", "generate"] * 3
        + ["generate", "generate", "embed", "generate", "generate"],
        time_of(original["start"]),
        time_of(original["end"]),
    )
    tasks = []
    for item in data["rounds"]:
        check(
            item["calls"] == 1 + len(item["candidates"])
            and all(len(set(c)) == 5 for c in item["candidates"].values()),
            "candidate count",
        )
        tasks += ["auto:embed"] + ["auto:generate"] * (item["calls"] - 1)
    receipts(
        data["automatic"] + data["questions"],
        tasks + ["ask:generate"] * 2,
        time_of(data["start"]),
        time_of(data["end"]),
    )
    check(len(checked) == 233, "setup + original + 41")
    with db.transaction() as c:
        check(
            fingerprint(c) == EXPECTED
            and not c.execute("pragma foreign_key_check").fetchall()
            and c.execute("pragma integrity_check").fetchone()[0] == "ok",
            "input and DB",
        )
        future = {
            tuple(r)
            for r in c.execute("""select a.id,d.company_id from articles a
          join company_documents d on d.published_at>a.published_at where a.id in (88,82,1,89)""")
        }
    check(data["pairs"] == decisions(db) and len(data["pairs"]) == 40, "results")
    check(
        len({(a, c) for a, c, *_ in data["pairs"]}) == 40
        and future == {(a, c) for a, c, s, _, _ in data["pairs"] if s == "pending"}
        and len(future) == 5,
        "dates",
    )
    counts = Counter(r[3] or r[2] for r in data["pairs"])
    print(dict(counts), dict(Counter(d["code"] for d in data["diagnostics"])))
    check(
        counts
        == Counter(held=21, direct=4, indirect=2, unrelated=7, pending=5, failed=1),
        "observed states",
    )
    diag = {(x["article_id"], x["company"]): x for x in data["diagnostics"]}
    check(
        len(diag) == len(data["diagnostics"]) == 22
        and diag[88, "amd"]["unknown_ko"] == "invalid_prose",
        "diagnostics",
    )
    for aid, ticker, state, relation, part in data["pairs"]:
        if state == "held":
            check(diag[aid, ticker]["code"] == "model_abstained", "model hold")
        if state == "failed":
            check(
                (aid, ticker) == (88, "amd")
                and diag[aid, ticker]["code"] == "invalid_unknown_ko",
                "failed",
            )
    expected = {
        (a, c): (r, p) for a, c, s, r, p in data["pairs"] if r in ("direct", "indirect")
    }
    shown = {}
    with TestClient(create_app(db)) as api:
        for ticker in prior["companies"]:
            for card in api.get("/briefings", params={"tickers": ticker}).json()[
                "items"
            ]:
                (match,) = card["matches"]
                article, filing = match["evidence"]
                aid = article["article_id"]
                key = (aid, ticker.lower())
                v = visible_match(db, card["event_id"], card["revision"], key[1])
                check(
                    key not in shown
                    and match["ticker"] == ticker
                    and v.article.url == article["url"]
                    and v.article.article_id == aid
                    and time_of(v.primary.published_at)
                    <= time_of(v.article.published_at)
                    and (
                        v.primary.document_id,
                        v.primary.document_version,
                        v.primary.part_id,
                    )
                    == (
                        filing["document_id"],
                        filing["document_version"],
                        filing["part_id"],
                    )
                    and v.primary.part_id
                    in next(
                        x["candidates"][key[1]]
                        for x in data["rounds"]
                        if x["article"] == aid
                    ),
                    "reference",
                )
                shown[key] = (match["relation"], filing["part_id"])
    check(expected == shown, "public matches")
    print("public", shown)
    a, b = data["turns"]
    check(
        a["answer"] != b["answer"]
        and all(
            r["history"] == n
            and r["http"] == 200
            and r["status"] == "answered"
            and r["same_pair"]
            and sorted(r["citations"]) == [1, 2]
            for n, r in enumerate((a, b))
        ),
        "QA",
    )
    check((BASE / "probe.json").exists(), "missing probe")
    probe = load(BASE / "probe.json")
    check(
        [(r["article"], r["company"]) for r in probe["rows"]] == [x[:2] for x in CASES],
        "probe",
    )
    receipts(
        probe["ids"],
        ["auto:generate"] * 5,
        time_of(probe["start"]),
        time_of(probe["end"]),
    )
    check(len(checked) == 238, "combined receipt count")
    print("Reconciled", len(checked), "records. Quality review is separate.")


if __name__ == "__main__":
    audit()
