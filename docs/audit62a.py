"""Review a local us_feeds --check capture, then replay it offline with rotating outages."""

import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx


def require(condition, message):
    if not condition:
        raise ValueError(message)


def snapshot(conn):
    require(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Integrity")
    require(not conn.execute("PRAGMA foreign_key_check").fetchall(), "Foreign keys")
    require(
        not conn.execute("SELECT 1 FROM model_calls").fetchone(),
        "Unexpected model call",
    )
    rows = {}
    for record in conn.execute(
        """SELECT s.feed_url,a.url,a.publisher,a.title,a.published_at,a.body_text,a.content_hash,
                  a.state,a.source_kind FROM articles a JOIN sources s ON s.id=a.source_id"""
    ):
        feed, url, publisher, title, when, body, digest, state, kind = record
        require(
            bool(body) and bool(title) and url not in rows,
            "Duplicate URL or missing text",
        )
        require((state, kind) == ("pending", "official"), "Not in collection queue")
        require(
            hashlib.sha256((title + "\n" + body).encode()).hexdigest() == digest,
            "Bad stored hash",
        )
        rows[url] = (feed, publisher, title, when, digest)
    states = {}
    for url, cursor, at, error in conn.execute(
        "SELECT feed_url,cursor_value,last_success_at,last_error FROM sources"
    ):
        require(at and not error, "Incomplete source")
        pos = json.loads(cursor)
        members = {link for link, row in rows.items() if row[0] == url}
        require(
            members and set(pos["recent"]) == members,
            "Source cursor or URL set mismatch",
        )
        require(pos["through"] == max(rows[x][3] for x in members), "Wrong watermark")
        states[url] = len(members)
    return rows, states


def rejected(path):
    result = set()
    for f in path.with_name(path.name + ".quarantine").glob("*.json"):
        require(
            hashlib.sha256(f.read_bytes()).hexdigest() == f.stem,
            "Damaged rejected record",
        )
        result.add(f.name)
    return result


def audit(folder):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from app import fed_feed as fed
    from app.db import Database, time_of
    from app.us_feeds import FEEDS, KEYS, WITH_FACTS, Collectors, supply

    report = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    at = time_of(report["utc"])
    file = folder / "test.sqlite3"
    include_facts = "facts" in report["results"]
    keys = WITH_FACTS if include_facts else KEYS
    urls = {fed.FEED: "fed", **{FEEDS[k].url: k for k in keys if k != "fed"}}
    require(len(urls) == len(keys), "Shared URL")
    with closing(
        sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)
    ) as conn:
        original, counts = snapshot(conn)
    require(counts.keys() == urls.keys(), "Missing source")
    for url, key in urls.items():
        entry = report["results"][key]
        require(
            entry["status"] == "ok" and entry["new"] == counts[url],
            "Live count mismatch",
        )

    def replay(request):
        url = str(request.url)
        if url in urls:
            key = urls[url]
            if key == down:
                return httpx.Response(429, headers={"Retry-After": "1800"})
            name = "press_monetary.xml" if key == "fed" else "feed.xml"
        else:
            require(
                fed.LINK.fullmatch(url) and url in original, "Unexpected detail URL"
            )
            key, name = "fed", url.rsplit("/", 1)[1]
        return httpx.Response(200, content=(folder / key / name).read_bytes())

    # A new DB per outage. The failed publisher is the only one that must wait.
    for target in keys:
        with TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "replay.sqlite3")
            with Collectors(
                db,
                transport=httpx.MockTransport(replay),
                pause=lambda _: None,
                include_facts=include_facts,
            ) as group:
                for delay in (
                    (0, 15, 30, 45, 60, 120) if include_facts else (0, 15, 30, 45)
                ):
                    down = target if delay == 0 else None
                    jobs = group.submit(now=at + timedelta(minutes=delay))
                    results = {k: f.result(timeout=30) for k, f in jobs.items()}
                    for url, key in urls.items():
                        r = results[key]
                        if key == "facts" and delay % 60:
                            require(r["status"] == "waiting", "Early fact sheet poll")
                            continue
                        if key == target and delay < 30:
                            require(
                                r.get("error") == "http_429"
                                if delay == 0
                                else r["status"] == "waiting",
                                "Missing cooldown",
                            )
                        else:
                            initial = (
                                delay == (60 if key == "facts" else 30)
                                if key == target
                                else delay == 0
                            )
                            require(
                                r["status"] == "ok"
                                and r["new"] == (counts[url] if initial else 0),
                                "Unexpected new count",
                            )
            with db.transaction() as c:
                require(snapshot(c) == (original, counts), "Recovered data differs")
            require(rejected(file) == rejected(db.path), "Rejected set differs")
            require(supply(db, at) == report["supply"], "Time windows differ")
    return {
        "publishers": len(counts) - int(include_facts),
        "feeds": len(counts),
        "urls": len(original),
        "quarantined": len(rejected(file)),
        "recovered_outages": len(keys),
        "windows": report["supply"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(audit(parser.parse_args().folder), indent=2))
