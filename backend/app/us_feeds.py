"""Independent one-shot intake of US government RSS feeds, without an NPU key."""

import argparse
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import timedelta
from html.parser import HTMLParser
from threading import Lock
from xml.etree import ElementTree as ET

import httpx

from . import company_filings
from . import fed_feed as fed
from .db import LIVE, Database, stamp, time_of
from .fed_feed import FeedError


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    channel: str
    path: str
    interval: int = 15


FEEDS = {
    "dol": Source(
        "U.S. Department of Labor",
        "https://www.dol.gov/rss/releases.xml",
        "DOL News Releases and Briefs",
        r"https://www\.dol\.gov/newsroom/releases/[a-z0-9-]+/[a-z0-9-]+/?",
    ),
    "eia": Source(
        "U.S. Energy Information Administration · Today in Energy",
        "https://www.eia.gov/rss/todayinenergy.xml",
        "Today in Energy",
        r"https://www\.eia\.gov/todayinenergy/detail\.php\?id=[0-9]+",
    ),
    "wh": Source(
        "The White House · Presidential Actions",
        "https://www.whitehouse.gov/presidential-actions/feed/",
        "Presidential Actions – The White House",
        r"https://www\.whitehouse\.gov/presidential-actions/[0-9]{4}/[0-9]{2}/[A-Za-z0-9_-]+/",
    ),
    "facts": Source(
        "The White House · Fact Sheets",
        "https://www.whitehouse.gov/fact-sheets/feed/",
        "Fact Sheets – The White House",
        r"https://www\.whitehouse\.gov/fact-sheets/[0-9]{4}/[0-9]{2}/[A-Za-z0-9_-]+/",
        interval=60,
    ),
}
KEYS = ("fed", "dol", "eia", "wh")
WITH_FACTS = (*KEYS, "facts")


class _Paragraphs(HTMLParser):
    """Exclude WordPress menus, share links, code and the syndicated footer."""

    def __init__(self, *, lists=False):
        super().__init__()
        self.parts = []
        self.line = None
        self.skip = 0
        self.lists = lists
        self.list_depth = 0

    def _flush(self):
        if self.line is not None:
            line = " ".join("".join(self.line).split())
            if line:
                self.parts.append(line)
            self.line = None

    def handle_starttag(self, tag, attrs):
        if tag in ("nav", "script", "style", "template", "noscript"):
            self.skip += 1
        if self.skip:
            return
        if (
            self.lists
            and tag in ("ul", "ol")
            and (self.list_depth or "wp-block-list" in (dict(attrs).get("class") or "").split())
        ):
            self._flush()
            self.list_depth += 1
        if self.list_depth and tag == "li":
            self._flush()
            self.line = []
        if tag == "p":
            classes = (dict(attrs).get("class") or "").split()
            self.line = [] if "wp-block-paragraph" in classes else None

    def handle_data(self, data):
        if not self.skip and self.line is not None:
            self.line.append(data)

    def handle_endtag(self, tag):
        if tag in ("nav", "script", "style", "template", "noscript"):
            self.skip = max(0, self.skip - 1)
        if self.skip:
            return
        if self.list_depth and tag in ("ul", "ol"):
            self._flush()
            self.list_depth -= 1
        if tag == "p" or (self.list_depth and tag == "li"):
            self._flush()


def _body(key, node):
    if key in ("wh", "facts"):
        parser = _Paragraphs(lists=key == "facts")
        parser.feed(node.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        parser.close()
        return "\n\n".join(parser.parts)
    return " ".join(html.unescape(node.findtext("description") or "").split())


def parse_items(key, raw):
    source = FEEDS[key]
    if re.search(rb"<!DOCTYPE|<!ENTITY|\x00", raw, re.IGNORECASE):
        raise FeedError("invalid_xml")
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, LookupError) as exc:
        raise FeedError("invalid_xml") from exc
    if root.tag != "rss" or root.findtext("channel/title") != source.channel:
        raise FeedError("wrong_feed")
    nodes = root.findall("channel/item")
    if len(nodes) > 100:
        raise FeedError("oversized_feed")
    groups = {}
    rejects = []
    for node in nodes:
        url = (node.findtext("link") or "").strip()
        if key == "dol" and url.startswith("http://www.dol.gov/"):
            url = "https://" + url.removeprefix("http://")
        title = " ".join((node.findtext("title") or "").split())
        body = _body(key, node)
        row = {
            "title": title,
            "url": url,
            "publisher": source.name,
            "body": body,
            "published_at": stamp(fed._date(node.findtext("pubDate") or "")),
        }
        if not title or not body:
            rejects.append(dict(row, reason="missing_content"))  # The other releases are still good.
            continue
        if not re.fullmatch(source.path, url):
            rejects.append(dict(row, reason="invalid_link"))
            continue
        group = groups.setdefault(url, [])
        if row not in group:
            group.append(row)
    valid = []
    for group in groups.values():
        if len(group) == 1:
            valid.extend(group)
        else:
            rejects.extend(dict(row, reason="conflicting_link") for row in group)
    valid.sort(key=lambda item: (item["published_at"], item["url"]))
    return valid, rejects, len(nodes)


def _poll(db, key, client, now, pause, folder):
    if key == "fed":
        return fed.poll(db, client, now=now, pause=pause, record=folder)
    source = FEEDS[key]

    def collect(sid, clock, position):
        requested_at = clock()
        data = fed.request_bytes(client, source.url, clock)
        if folder:
            (folder / "feed.xml").write_bytes(data)
        rows, rejects, total = parse_items(key, data)
        for rejected in rejects:
            fed._archive(db, rejected, suffix="quarantine")
        if rejects and not rows:
            raise FeedError("no_valid_links")
        result = fed.save_entries(db, sid, clock, position, rows, requested_at)
        return dict(result, received=total, quarantined=len(rejects))

    return fed.poll_source(db, source.name, source.url, source.interval, collect, now=now)


class Collectors:
    """Submit without waiting for a different source. At most one in-flight poll per key."""

    def __init__(
        self,
        db,
        *,
        transport=None,
        pause=time.sleep,
        record=None,
        include_facts=False,
        companies=(),
        contact=None,
    ):
        self.db = db
        self.transport = transport
        self.pause = pause
        self.record = record
        self.lock = Lock()
        self.pending = {}
        self.companies = tuple(companies)
        self.contact = contact
        company_filings.register(db, self.companies)
        self.keys = (WITH_FACTS if include_facts else KEYS) + (("sec",) if self.companies else ())
        self.pool = ThreadPoolExecutor(max_workers=len(self.keys))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.pool.shutdown()

    def _filings(self, now):
        with httpx.Client(
            timeout=20,
            trust_env=False,
            transport=self.transport,
            headers={"User-Agent": company_filings.user_agent(self.contact)},
        ) as client:
            return company_filings.poll(self.db, self.companies, client, now=now, pause=self.pause)

    def _run(self, key, now):
        try:
            if key == "sec":
                return self._filings(now)
            folder = self.record / key if self.record else None
            if folder:
                folder.mkdir(exist_ok=True)
            with httpx.Client(
                timeout=20,
                trust_env=False,
                transport=self.transport,
                headers={"User-Agent": "NewsControlRoom/0.1 (academic RSS reader)"},
            ) as client:
                return _poll(self.db, key, client, now, self.pause, folder)
        except Exception as exc:  # noqa: BLE001 - isolate the worker boundary, report type only.
            return {"status": "error", "error": "source_exception", "kind": type(exc).__name__}

    def submit(self, *, now=None):
        """Returns only newly submitted futures. A busy source keeps its original future."""
        with self.lock:
            jobs = {}
            for key in self.keys:
                if key in self.pending and not self.pending[key].done():
                    continue
                jobs[key] = self.pending[key] = self.pool.submit(self._run, key, now)
            return jobs


def supply(db, at):
    """Count stored unique releases in a clean capture. Publication time is from RSS."""
    report = {}
    with db.transaction() as c:
        for key in WITH_FACTS:
            url = fed.FEED if key == "fed" else FEEDS[key].url
            times = [
                time_of(row[0])
                for row in c.execute(
                    """SELECT a.published_at FROM articles a JOIN sources s ON a.source_id=s.id
                   WHERE s.feed_url=? ORDER BY a.published_at""",
                    (url,),
                )
            ]
            if not times:
                continue
            report[key] = {
                "stored": len(times),
                "oldest": stamp(times[0]),
                "latest": stamp(times[-1]),
                "windows": {},
            }
            for days in (1, 7, 30):
                start = at - timedelta(days=days)
                report[key]["windows"][str(days)] = {
                    "published": sum(start < t <= at for t in times),
                    "starts_after_window": times[0] > start,
                }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Capture four feeds in a new test database")
    mode.add_argument("--run", action="store_true", help="One due cycle against the service database")
    parser.add_argument(
        "--facts",
        action="store_true",
        help="Include White House fact sheets (same publisher, separate feed)",
    )
    args = parser.parse_args()
    folder = None
    if args.check:
        folder = (
            LIVE.parent
            / ("check62b" if args.facts else "check62a")
            / time_of().strftime("%Y%m%dT%H%M%S%fZ")
        )
        folder.mkdir(parents=True)
        print(folder, flush=True)
    db = Database(folder / "test.sqlite3" if folder else LIVE)
    results = {}
    with Collectors(db, record=folder, include_facts=args.facts) as collectors:
        jobs = {f: k for k, f in collectors.submit().items()}
        for future in as_completed(jobs):
            key = jobs[future]
            results[key] = future.result()
            print(key, json.dumps(results[key]), flush=True)
    if folder:
        at = time_of()
        report = {"utc": stamp(at), "results": results, "supply": supply(db, at)}
        (folder / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("stored", {k: v["stored"] for k, v in report["supply"].items()})
    return int(
        any(v["status"] == "error" or (args.check and not v.get("new")) for v in results.values())
    )


if __name__ == "__main__":
    raise SystemExit(main())
