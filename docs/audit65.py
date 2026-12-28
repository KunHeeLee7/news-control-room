"""Reconcile live 6.5 trials without model or news requests."""

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.annual_setup import GENERATOR, MODEL
from app.db import Database, time_of
from app.main import create_app
from app.match_store import visible_match
from app.news_loop import INSTITUTIONS, TRIAL, status


def require(condition, label):
    if not condition:
        raise ValueError(label)


def audit(folder):
    r = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    cycles = r["cycles"]
    require(
        r["scope"] == "trial" and tuple(r["companies"]) == TRIAL and len(cycles) == 2,
        "two trial cycles",
    )
    require(
        (time_of(cycles[1]["start"]) - time_of(cycles[0]["end"])).total_seconds()
        >= 59.9,
        "interval",
    )
    require(cycles[0]["maintenance"]["index"] == "ready", "initial index")
    ids = r["requests"]
    require(
        0
        < len(ids)
        == len(set(ids))
        == sum(x["calls"] for x in cycles)
        <= r["cap"]
        == 56,
        "budget",
    )
    require(all(len(x["processed"]) <= 2 for x in cycles), "batch size")
    path = folder / "trial.sqlite3"
    require(path.exists(), "missing database")
    db = Database(path)
    with db.transaction() as c:
        require(
            c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and not c.execute("PRAGMA foreign_key_check").fetchall(),
            "SQLite",
        )
        require(
            not c.execute("SELECT 1 FROM model_calls").fetchone(),
            "unexpected local ledger",
        )
        articles = {
            a["id"]: a
            for a in c.execute(
                "SELECT a.*,s.feed_url FROM articles a JOIN sources s ON a.source_id=s.id"
            )
        }
        require(
            len(articles)
            == sum(s.get("new", 0) for x in cycles for s in x["sources"].values()),
            "ingested count",
        )
        for row in articles.values():
            require(
                row["feed_url"] in INSTITUTIONS
                and r["start"] <= row["collected_at"] <= r["end"],
                "source or collection time",
            )
            require(
                hashlib.sha256(
                    (row["title"] + "\n" + row["body_text"]).encode()
                ).hexdigest()
                == row["content_hash"],
                "article hash",
            )
        processed = [p for x in cycles for p in x["processed"]]
        versions = list(
            c.execute("SELECT event_id,revision,article_id FROM event_versions")
        )
        require(len({v[2] for v in versions}) == len(versions), "duplicate version")
        require(
            {v[2] for v in versions}
            == {
                p["article_id"]
                for p in processed
                if p.get("action") in ("create", "update")
            },
            "publication",
        )
        expected = {
            (e, r, t, rel)
            for e, r, t, rel in c.execute("""SELECT e.id,e.revision,m.company_id,m.relation FROM events e
            JOIN event_companies m ON e.id=m.event_id AND e.revision=m.revision
            WHERE m.state='done' AND m.relation IN ('direct','indirect')""")
        }
        require(
            all(
                status(db)[k] == cycles[-1][k]
                for k in ("articles", "events", "matches")
            ),
            "counters",
        )
    url = (folder.parents[1] / "news.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as c:
        calls = [
            c.execute(
                "SELECT id,task,model,outcome,elapsed_ms,started_at FROM model_calls WHERE request_id=?",
                (rid,),
            ).fetchone()
            for rid in ids
        ]
        require(all(calls), "ledger")
        for e, _, _ in versions:
            require(
                not c.execute("SELECT 1 FROM events WHERE id=?", (e,)).fetchone(),
                "trial event in service DB",
            )
    require(
        all(
            model == {"embed": MODEL, "generate": GENERATOR}[task]
            and outcome == "ok"
            and r["start"] <= at <= r["end"]
            for _, task, model, outcome, _, at in calls
        ),
        "model or time",
    )
    require({c[1] for c in calls} == {"embed", "generate"}, "models")
    for cycle in cycles:
        require(
            sum(cycle["start"] <= c[5] <= cycle["end"] for c in calls)
            == cycle["calls"],
            "cycle ledger",
        )
    found = set()
    with TestClient(create_app(db)) as api:
        require(api.get("/events").status_code == 200, "general feed")
        for ticker in TRIAL:
            response = api.get("/briefings", params={"tickers": ticker.upper()})
            require(response.status_code == 200, "briefings")
            for card in response.json()["items"]:
                eid, rev = card["event_id"], card["revision"]
                detail = api.get(f"/events/{eid}?include_revision=true").json()
                require(
                    detail["revision"] == rev
                    and detail["title_ko"] == card["title_ko"],
                    "detail",
                )
                (match,) = card["matches"]
                require(match["ticker"] == ticker.upper(), "ticker filter")
                news, filing = match["evidence"]
                verified = visible_match(db, eid, rev, ticker)
                require(
                    verified and verified.article.article_id == news["article_id"],
                    "article",
                )
                a = articles[news["article_id"]]
                require(
                    a["url"] == news["url"]
                    and any(u["url"] == news["url"] for u in detail["updates"]),
                    "article link",
                )
                lead = verified.primary
                for key in (
                    "document_id",
                    "document_version",
                    "url",
                    "part_id",
                    "section",
                ):
                    require(filing[key] == getattr(lead, key), "citation")
                require(
                    all(
                        time_of(p.published_at) <= time_of(a["published_at"])
                        for p in verified.paragraphs
                    ),
                    "future filing",
                )
                found.add((eid, rev, ticker, match["relation"]))
                print(
                    ticker,
                    match["relation"],
                    news["article_id"],
                    lead.document_id,
                    lead.part_id,
                )
    require(found and found == expected, "visible company matches")
    print(
        "Verified",
        len(articles),
        "articles",
        len(versions),
        "versions",
        len(found),
        "matches",
    )
    for task in ("embed", "generate"):
        times = [c[4] for c in calls if c[1] == task]
        print(task, len(times), sum(times), "ms", min(times), max(times))
    print("Ledger", calls[0][0], calls[-1][0], dict(Counter(x[3] for x in calls)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    audit(parser.parse_args().folder.resolve())
