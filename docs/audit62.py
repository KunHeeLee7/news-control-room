"""Read-only checks on an app.fed_feed --check folder. No live requests or API key."""

import argparse
import hashlib
import html
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import httpx


def require(condition, message):
    if not condition:
        raise ValueError(message)


def audit(folder):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from app.db import Database, time_of
    from app.fed_feed import FEED, LINK, NAME, parse_release, poll

    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    require(
        result["status"] == "ok" and result["phase"] == "initial",
        "Need successful initial run",
    )
    raw = (folder / "press_monetary.xml").read_bytes()
    rss = ET.fromstring(raw).findall("channel/item")
    require(len(rss) == result["new"] == result["details"] > 0, "Incomplete capture")
    expected = {}
    for item in rss:
        url = item.findtext("link").strip()
        require(
            LINK.fullmatch(url) and url not in expected,
            "Invalid source or repeated URL",
        )
        file = (folder / url.rsplit("/", 1)[1]).read_bytes()
        headline = re.search(
            r'<h3 class="title">(.*?)</h3>', file.decode("utf-8-sig"), re.DOTALL
        )
        require(headline, "Missing announcement heading")
        title = " ".join(html.unescape(re.sub("<[^>]*>", "", headline[1])).split())
        require(
            title == " ".join(item.findtext("title").split()),
            "HTML/RSS headline mismatch",
        )
        when = datetime.strptime(
            item.findtext("pubDate").strip(), "%a, %d %b %Y %H:%M:%S GMT"
        )
        body = parse_release(file)
        require(
            not any(
                x in body for x in ("For media inquiries", "Share", "Last Update:")
            ),
            "Footer",
        )
        content_hash = hashlib.sha256((title + "\n" + body).encode()).hexdigest()
        expected[url] = (title, when.replace(tzinfo=UTC), body, content_hash)

    def compare(conn):
        require(
            conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Integrity"
        )
        require(not conn.execute("PRAGMA foreign_key_check").fetchall(), "Foreign keys")
        require(
            conn.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0,
            "Model call",
        )
        rows = conn.execute(
            """SELECT url,title,published_at,body_text,content_hash,publisher,state,source_kind
               FROM articles"""
        ).fetchall()
        require(len(rows) == len(expected), "Row count")
        for url, title, published, body, digest, publisher, state, kind in rows:
            require(
                (title, time_of(published), body, digest) == expected[url],
                "Stored item mismatch",
            )
            require(
                (publisher, state, kind) == (NAME, "pending", "official"),
                "Unexpected queue state",
            )
        location, success, error, feed = conn.execute(
            "SELECT cursor_value,last_success_at,last_error,feed_url FROM sources"
        ).fetchone()
        position = json.loads(location)
        require(
            set(position["recent"]) == expected.keys() and feed == FEED and not error,
            "Source state",
        )
        require(
            time_of(position["through"]) == max(v[1] for v in expected.values()),
            "Wrong watermark",
        )
        return time_of(success)

    uri = (folder / "test.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        at = compare(conn)

    def replay(request):
        url = str(request.url)
        require(url == FEED or url in expected, "Unexpected replay URL")
        return httpx.Response(
            200, content=(folder / url.rsplit("/", 1)[1]).read_bytes()
        )

    # Always discard the replay DB. Only the actual check folder is durable.
    with (
        TemporaryDirectory() as tmp,
        httpx.Client(transport=httpx.MockTransport(replay)) as client,
    ):
        path = Path(tmp) / "replay.sqlite3"
        cycles = []
        for minutes in (0, 15, 1440):
            db = Database(path)
            cycle = poll(
                db, client, now=at + timedelta(minutes=minutes), pause=lambda _: None
            )
            require(
                cycle["status"] == "ok" and cycle["corrections"] == 0, "Replay failure"
            )
            with db.transaction() as c:
                compare(c)
            cycles.append((cycle["new"], cycle["details"]))
        n = len(expected)
        require(cycles == [(n, n), (0, 0), (0, n)], "Duplicate or redundant fetch")
        seen = []
        while job := db.claim_next(at):
            seen.append(job["article_id"])
        require(
            len(set(seen)) == len(seen) == n, "Queue did not yield each release once"
        )
    return {
        "rss_sha256": hashlib.sha256(raw).hexdigest(),
        "verified": n,
        "distinct_times": len({v[1] for v in expected.values()}),
        "body_characters": sum(len(v[2]) for v in expected.values()),
        "replay_new_and_details": cycles,
        "queue_claims": len(seen),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(audit(parser.parse_args().folder), indent=2))
