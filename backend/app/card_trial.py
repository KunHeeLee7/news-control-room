"""Replay a verified EIA input in a disposable DB. Never requeue a production article."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .annual_setup import GENERATOR, live_settings
from .db import LIVE, Database, time_of
from .news_loop import Meter
from .pipeline import PROMPT_VERSION, NewsWorker
from .rngd import RngdError
from .sec_annual import Problem, record

URL = "https://www.eia.gov/todayinenergy/detail.php?id=68484"
DIGEST = "aab9ad3a1d31efb981ac3341bfacedcdd5443b878d40e67ac4dc9df3c7d831af"
PUBLISHED = "2026-11-18T14:00:00.000000Z"
PUBLISHER = "U.S. Energy Information Administration · Today in Energy"


def read_sample(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        c.row_factory = sqlite3.Row
        row = c.execute(
            """SELECT title,body_text AS body,published_at,url FROM articles
               WHERE url=? AND source_kind='official' AND content_hash=? AND published_at=?
               AND publisher=?""",
            (URL, DIGEST, PUBLISHED, PUBLISHER),
        ).fetchone()
    if not row or not row["body"]:
        raise ValueError("sample_missing")
    if hashlib.sha256((row["title"] + "\n" + row["body"]).encode()).hexdigest() != DIGEST:
        raise ValueError("sample_changed")
    return dict(row) | {"publisher": PUBLISHER}


def replay(item, client):
    # No candidate events or companies. At most two label calls and two card calls.
    with TemporaryDirectory() as folder:
        path = Path(folder) / "trial.db"
        db = Database(path, demo=True)
        source = db.source("EIA", "official", URL, 15)
        db.save_batch(source, [item])
        worker = NewsWorker(db, client.settings, company_ids=())
        worker.client = client
        result = worker.run_once()
        report = {
            "version": PROMPT_VERSION,
            "state": result["state"] if result else "not_claimed",
            "reason": result.get("reason") if result else None,
            "diagnostics": worker.diagnostics,
        }
        restored = Database(path, demo=True)
        if report["state"] == "done":
            again = restored.save_batch(source, [item])
            report["deduplicated"] = again == {"new": [], "changed": []} and not restored.claim_next()
        with restored.transaction() as c:
            report["events"] = c.execute("select count(*) from events").fetchone()[0]
            report["versions"] = c.execute("select count(*) from event_versions").fetchone()[0]
            report["integrity"] = (
                c.execute("pragma integrity_check").fetchone()[0] == "ok"
                and not c.execute("pragma foreign_key_check").fetchone()
            )
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    try:
        if args.source.resolve() == LIVE.resolve():
            raise ValueError("separate_source_required")
        item = read_sample(args.source)
        cfg = live_settings()
        if cfg.model != GENERATOR:
            raise ValueError("unexpected_model")
        ledger = Database(LIVE)
        client = Meter(cfg, ledger, 4, purpose="auto")
        report = replay(item, client)
        with ledger.transaction() as c:
            calls = [
                tuple(
                    c.execute(
                        "select id,outcome,elapsed_ms from model_calls where request_id=?", (rid,)
                    ).fetchone()
                )
                for rid in client.ids
            ]
        passed = (
            report["state"] == "done"
            and report["deduplicated"]
            and report["integrity"]
            and report["events"] == report["versions"] == 1
            and 2 <= len(calls) <= 4
            and all(row[1] == "ok" for row in calls)
        )
        finished = time_of()
        summary = dict(report, calls=calls, model=cfg.model, checked=passed, utc=finished.isoformat())
        record(LIVE.parent / "card-trial-i5" / finished.strftime("%Y%m%dT%H%M%S%fZ.json"), summary)
        print(json.dumps(summary))
        return 0 if passed else 1
    except (RngdError, Problem, OSError, ValueError, sqlite3.Error) as exc:
        print("trial stopped", exc.code if isinstance(exc, RngdError) else type(exc).__name__)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
