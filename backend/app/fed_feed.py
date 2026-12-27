"""One bounded poll of the Board's monetary policy feed. No LLM or scheduler."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
from datetime import timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET

import httpx

from .db import LIVE, Database, stamp, time_of

FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"
NAME = "Federal Reserve Board · Monetary Policy"
LINK = re.compile(
    r"https://www\.federalreserve\.gov/newsevents/pressreleases/monetary[0-9]{8}[a-z]\.htm"
)
INTERVAL = 15
REFRESH = timedelta(days=1)
# Shorter than the worker's one-minute round, so a source without a connection is asked every round.
RECONNECT = timedelta(seconds=30)
LIMIT = 2_000_000


class FeedError(Exception):
    def __init__(self, code, retry=None):
        super().__init__(code)
        self.code = code
        self.retry = retry


def _digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


def _date(value):
    try:
        return time_of(parsedate_to_datetime(value))
    except (ValueError, TypeError, IndexError, OverflowError) as exc:
        raise FeedError("invalid_time") from exc


def parse_feed(data):
    try:
        text = data.decode("utf-8-sig")
        if re.search(r"<!DOCTYPE|<!ENTITY|\x00", text, re.IGNORECASE):
            raise FeedError("invalid_xml")
        root = ET.fromstring(text)
    except (ET.ParseError, UnicodeError) as exc:
        raise FeedError("invalid_xml") from exc
    if root.tag != "rss" or root.findtext("channel/title") != "FRB: Press Release - Monetary Policy":
        raise FeedError("wrong_feed")
    rows = {}
    for item in root.findall("channel/item"):
        url = (item.findtext("link") or "").strip()
        title = " ".join((item.findtext("title") or "").split())
        if not LINK.fullmatch(url) or not title:
            raise FeedError("invalid_item")
        published = stamp(_date(item.findtext("pubDate") or ""))
        record = {"url": url, "title": title, "published_at": published, "publisher": NAME}
        if url in rows and rows[url] != record:
            raise FeedError("conflicting_items")
        rows[url] = record
    if len(rows) > 50:
        raise FeedError("oversized_feed")
    return sorted(rows.values(), key=lambda x: (x["published_at"], x["url"]))


class _Release(HTMLParser):
    """Only the Fed release column after the release time, never navigation or scripts."""

    def __init__(self):
        super().__init__()
        self.marked = False
        self.depth = 0
        self.skip = 0
        self.done = False
        self.parts = []
        self.line = []

    def _flush(self):
        text = " ".join("".join(self.line).split())
        self.line.clear()
        if re.match(
            r"For media inquiries|Last Update:|Media contact|For press inquiries", text, re.IGNORECASE
        ):
            self.done = True
        elif text and not self.done:
            self.parts.append(text)

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag in {"script", "style", "noscript", "template"}:
            self.skip += 1
        if self.skip or self.done:
            return
        # Some Board pages omit the end tag before the share menu.
        if tag == "p" and "releaseTime" in classes:
            self.marked = True
        if tag == "div" and (self.depth or (self.marked and "col-sm-8" in classes)):
            self.depth += 1
        if self.depth and tag in {"p", "li", "br", "h3", "h4", "div"}:
            self._flush()

    def handle_data(self, data):
        if self.depth and not self.skip and not self.done:
            self.line.append(data)

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"}:
            self.skip = max(0, self.skip - 1)
        if self.skip or not self.depth:
            return
        if tag in {"p", "li", "h3", "h4", "div"}:
            self._flush()
        if tag == "div":
            self.depth -= 1
            if not self.depth:
                self.done = True


def parse_release(data):
    parser = _Release()
    try:
        parser.feed(data.decode("utf-8-sig"))
        parser.close()
    except (UnicodeError, ValueError, AssertionError) as exc:
        raise FeedError("invalid_html") from exc
    body = "\n\n".join(parser.parts)
    if not body or parser.depth:
        raise FeedError("missing_release")
    return body


def _download(client, url, clock):
    if url != FEED and not LINK.fullmatch(url):
        raise FeedError("invalid_url")
    return request_bytes(client, url, clock)


def request_bytes(client, url, clock):
    """Read a fixed, caller-approved feed or a validated Fed detail URL."""
    with client.stream("GET", url, follow_redirects=False) as response:
        if response.status_code != 200:
            wait = response.headers.get("retry-after", "").strip()
            retry = None
            if wait:
                try:
                    retry = clock() + timedelta(seconds=int(wait)) if wait.isdigit() else _date(wait)
                except (ValueError, OverflowError, FeedError):
                    pass
            raise FeedError(f"http_{response.status_code}", retry)
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            data.extend(chunk)
            if len(data) > LIMIT:
                raise FeedError("too_large")
        if not data.strip():
            raise FeedError("empty_response")
        return bytes(data)


def _archive(db, item, *, suffix="corrections"):
    """Durably preserve changed input before advancing the source position."""
    content = json.dumps(item, ensure_ascii=False, sort_keys=True)
    folder = db.path.with_name(db.path.name + "." + suffix)
    folder.mkdir(exist_ok=True)
    target = folder / (_digest(content) + ".json")
    if target.exists():
        if target.read_bytes() != content.encode():
            raise FeedError("damaged_correction")
        return False
    temp = None
    try:
        with NamedTemporaryFile(dir=folder, delete=False) as f:
            temp = Path(f.name)
            f.write(content.encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return True


def _collect(db, sid, client, clock, position, pause, record):
    def get(url):
        data = _download(client, url, clock)
        if record:
            (record / url.rsplit("/", 1)[1]).write_bytes(data)
        return data

    requested_at = clock()
    items = parse_feed(get(FEED))

    def detail(url):
        pause(1)
        return parse_release(get(url))

    return save_entries(db, sid, clock, position, items, requested_at, detail=detail)


def save_entries(db, sid, clock, position, items, now, *, detail=None):
    """Commit a feed snapshot only after all changed inputs have been preserved."""
    recent = position.get("recent", {})
    latest = position.get("through", "")
    gap = position.get("gap")
    oldest = min((item["published_at"] for item in items), default="")
    if latest and oldest > latest:
        # The list no longer reaches the last release seen. What came between may already be gone.
        gap = [latest, oldest]
    updated = dict(recent) if not items else {}
    fetched = []
    corrections = 0
    for item in items:
        url = item["url"]
        latest = max(latest, item["published_at"])
        meta = _digest(json.dumps(item, sort_keys=True))
        saved = recent.get(url)
        with db.transaction() as c:
            existing = c.execute(
                "SELECT source_id,content_hash,published_at FROM articles WHERE url=?", (url,)
            ).fetchone()
        if existing and existing["source_id"] != sid:
            raise FeedError("different_source")
        if existing and saved and saved["meta"] == meta and now < time_of(saved["checked"]) + REFRESH:
            updated[url] = saved
            continue
        if detail is not None:
            item["body"] = detail(url)
        digest = _digest(item["title"] + "\n" + item["body"])
        if existing and (
            existing["content_hash"] != digest or existing["published_at"] != item["published_at"]
        ):
            corrections += int(_archive(db, item))
        updated[url] = {"meta": meta, "checked": stamp(now)}
        fetched.append(item)
    place = {"through": latest, "recent": updated} | ({"gap": gap} if gap else {})
    cursor = json.dumps(place, sort_keys=True)
    result = db.save_batch(sid, fetched, cursor, now=clock())
    return {
        "status": "ok",
        "phase": "incremental" if position else "initial",
        "source_id": sid,
        "items": len(items),
        "details": len(fetched) if detail is not None else 0,
        "new": len(result["new"]),
        "corrections": corrections,
        "through": latest or None,
    }


def poll(db, client, *, now=None, pause=time.sleep, record=None):
    """Poll once when due. Persist wait periods even across process restarts."""

    def collect(sid, clock, position):
        return _collect(db, sid, client, clock, position, pause, record)

    return poll_source(db, NAME, FEED, INTERVAL, collect, now=now)


def poll_source(db, name, feed_url, interval, collect, *, now=None):
    """Keep cooldowns, cursors and commits scoped to the registered source."""
    fixed = time_of(now) if now is not None else None

    def clock():
        return fixed or time_of()

    now = clock()
    sid = db.source(name, "official", feed_url, interval)
    with db.transaction() as c:
        row = c.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if not row["enabled"]:
        return {"status": "disabled", "source_id": sid}
    delay = timedelta(minutes=max(row["interval_min"], interval))
    if row["last_error"] and "|" in row["last_error"]:
        due = time_of(row["last_error"].split("|", 1)[1])
    elif row["last_success_at"]:
        due = time_of(row["last_success_at"]) + delay
    else:
        due = now
    if now < due:
        return {"status": "waiting", "source_id": sid, "retry_at": stamp(due)}
    try:
        position = json.loads(row["cursor_value"] or "{}")
        return collect(sid, clock, position)
    except FeedError as exc:
        code, retry = exc.code, exc.retry
    except httpx.HTTPError as exc:
        code, retry = ("timeout" if isinstance(exc, httpx.TimeoutException) else "network"), None
        # Nothing reached the site, or it broke off for the first time. Do not wait a whole interval.
        if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)) or not row["last_error"]:
            delay = RECONNECT
    except (sqlite3.Error, OSError):
        code, retry = "storage", None
    except Exception:
        db.source_error(sid, f"source_exception|{stamp(clock() + delay)}")
        raise
    until = stamp(max(clock() + delay, retry or now))
    db.source_error(sid, f"{code}|{until}")
    return {"status": "error", "source_id": sid, "error": code, "retry_at": until}


def main():
    parser = argparse.ArgumentParser(description="Collect Federal Reserve monetary releases once.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true", help="Use the local service database")
    mode.add_argument("--check", action="store_true", help="New isolated DB and response sample")
    args = parser.parse_args()
    folder = None
    if args.check:
        folder = LIVE.parent / "check62" / time_of().strftime("%Y%m%dT%H%M%S%fZ")
        folder.mkdir(parents=True)
    db = Database(folder / "test.sqlite3" if folder else LIVE)
    with httpx.Client(
        timeout=20, trust_env=False, headers={"User-Agent": "NewsControlRoom/0.1 (academic RSS reader)"}
    ) as client:
        result = poll(db, client, record=folder)
    if folder:
        (folder / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(folder)
    print(json.dumps(result, indent=2))
    return int(result["status"] == "error")


if __name__ == "__main__":
    raise SystemExit(main())
