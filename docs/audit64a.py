"""Check a 6.4-A live trial in a separate process without sending any model request."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.annual_setup import DIM, ENDPOINT, GENERATOR, MODEL
from app.db import Database, time_of
from app.main import create_app
from app.match_store import visible_match
from app.pipeline import NewsWorker
from app.readiness_trial import KEY
from app.repair_trial import open_copy
from app.rngd import RngdSettings


def require(ok, message):
    if not ok:
        raise ValueError(message)


class NoRequests:
    @staticmethod
    def embed(_):
        raise AssertionError("Unexpected model call")

    generate = embed


def audit(folder):
    r = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    require(r["live"] and r["status"] == "ok" and r["synthetic_news"], "trial")
    require(r["waiting_calls"] == r["duplicate_calls"] == 0, "repeat")
    require(
        [(x["task"], x["status"]) for x in r["calls"]]
        == [("embed", "ok"), ("generate", "ok")],
        "calls",
    )
    url = (folder.parents[2] / "news.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as c:
        calls = c.execute(
            "SELECT task,model,outcome,elapsed_ms FROM model_calls WHERE started_at BETWEEN ? AND ? ORDER BY id",
            (r["utc"], r["end"]),
        ).fetchall()
        require(
            [row[:3] for row in calls]
            == [("embed", MODEL, "ok"), ("generate", GENERATOR, "ok")],
            "ledger or concurrent activity",
        )
        require(
            not c.execute("SELECT 1 FROM events WHERE id=?", KEY[:1]).fetchone(),
            "test event leaked",
        )
    path = folder / "trial.sqlite3"
    require(
        path.is_file()
        and (folder / "trial.knowledge.chroma" / "chroma.sqlite3").is_file(),
        "missing trial DB",
    )
    db = Database(path)

    def counts():
        with db.transaction() as c:
            return [
                c.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                for table in (
                    "events",
                    "event_versions",
                    "event_companies",
                    "match_evidence",
                    "model_calls",
                )
            ]

    visible = visible_match(db, *KEY)
    require(
        visible and visible.result.relation == r["relation"] == "direct", "judgment"
    )
    require(
        visible.primary.part_id == r["lead"]
        and visible.primary.document_id == r["doc"],
        "lead",
    )
    require(
        all(
            time_of(p.published_at) <= time_of(visible.article.published_at)
            and p.company_id == KEY[2]
            for p in visible.paragraphs
        ),
        "time or company",
    )
    before = counts()
    require(before == [1, 1, 1, len(visible.paragraphs), 0], "row counts")
    cfg = RngdSettings(
        ENDPOINT, "unused-credential", GENERATOR, MODEL, DIM, 60, max_retries=0
    )
    with open_copy(db) as index:
        worker = NewsWorker(db, cfg, company_ids=[KEY[2]], index=index)
        worker.client = NoRequests()
        require(
            not worker.waiting()
            and worker.filings_ready() is None
            and worker.resume_one() is None,
            "repeat",
        )
        require(index.collection.count() == r["rows"] == 2450, "vector count")
    with TestClient(create_app(db)) as api:
        require(api.get("/events/" + KEY[0]).status_code == 200, "event")
        items = api.get("/briefings?tickers=NVDA").json()["items"]
        require(len(items) == 1 and len(items[0]["matches"]) == 1, "feed")
        match = items[0]["matches"][0]
        article, filing = match["evidence"]
        require(
            match["relation"] == "direct"
            and article["article_id"] == visible.article.article_id,
            "source",
        )
        require(
            (
                filing["document_id"],
                filing["document_version"],
                filing["part_id"],
                filing["url"],
            )
            == (
                r["doc"],
                visible.primary.document_version,
                r["lead"],
                visible.primary.url,
            ),
            "public citation",
        )
    require(before == counts(), "changed after reopening")
    return {
        "rows": before,
        "references": [p.part_id for p in visible.paragraphs],
        "lead": r["lead"],
        "ledger_ms": [c[3] for c in calls],
        "seconds": (
            datetime.fromisoformat(r["end"]) - datetime.fromisoformat(r["utc"])
        ).total_seconds(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    print(json.dumps(audit(parser.parse_args().trial.resolve()), indent=2))
