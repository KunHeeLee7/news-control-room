"""One-shot RSS observation. Only aggregate counts and one credited sample per source."""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from statistics import median
from uuid import uuid4

import httpx

from .db import stamp, time_of
from .rss_parse import ParsedFeed
from .rss_poll import FeedPoller, PollResult
from .rss_sources import SOURCES, Use, source_for

KEYS = ("cdw", "fed_bcreg")
REPORT_DIR = Path(__file__).resolve().parents[1] / "data" / "rss-probe"


def _windows(feed: ParsedFeed | None, measured: bool, at: datetime) -> dict:
    # Count a URL once, using its latest publication in this snapshot, never updated_at.
    by_url = {}
    for row in feed.items if feed else ():
        published = time_of(row.published_at)
        if published <= at and (row.url not in by_url or published > by_url[row.url]):
            by_url[row.url] = published
    since = at - timedelta(days=1)
    times = sorted(t for t in by_url.values() if since < t)
    gaps = [(b - a).total_seconds() for a, b in pairwise(times)]
    windows = {}
    for hours in (1, 6, 24):
        cutoff = at - timedelta(hours=hours)
        windows[f"last_{hours}h_urls"] = sum(t > cutoff for t in times) if measured else None
    return {
        **windows,
        "oldest_at": stamp(min(by_url.values())) if by_url else None,
        "last_24h_active_hours": len({(t.date(), t.hour) for t in times}) if measured else None,
        "last_24h_median_gap_seconds": median(gaps) if gaps else None,
        "last_24h_max_gap_seconds": max(gaps, default=None),
    }


def _summary(key: str, result: PollResult, feed: ParsedFeed | None, at: datetime) -> dict:
    measured = feed is not None or result.state.error == "no_valid_items"
    items = feed.items if feed else ()
    latest = max(items, key=lambda row: row.published_at, default=None)
    sample = None
    source = source_for(key, Use.DISPLAY_TITLE, enabled=frozenset(KEYS))
    if latest and source:
        sample = {
            "publisher": source.publisher,
            "ai_authored": source.mark_ai_authored,
            "title": latest.title,
            "url": latest.url,
        }
    return {
        "feed_url": SOURCES[key].feed_url,
        "status": result.status,
        "http_status": result.http_status,
        "error": result.state.error,
        "format": feed.format if feed else None,
        "received_at": stamp(result.state.last_success_at) if result.state.last_success_at else None,
        "total": len(items) + sum(result.rejected.values()) if measured else None,
        "accepted": len(items) if measured else None,
        "rejected": result.rejected if measured else None,
        "unique_urls": len({row.url for row in items}) if measured else None,
        **_windows(feed, measured, at),
        "latest_at": latest.published_at if latest else None,
        "sample": sample,
    }


async def measure(
    *, transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], datetime] = time_of
) -> dict:
    """Read each approved source once. Do not retry or change the service configuration."""
    poller = FeedPoller(clock=clock)

    async def one(key: str):
        received: list[ParsedFeed] = []
        result = await poller.poll(
            key, enabled=frozenset(KEYS), accept=received.append, transport=transport
        )
        return key, result, received[0] if received else None

    results = await asyncio.gather(*(one(key) for key in KEYS))
    at = time_of(clock())
    return {
        "checked_at": stamp(at),
        "sources": {key: _summary(key, result, feed, at) for key, result, feed in results},
    }


def _save_counts(report: dict) -> Path:
    """Persist only fixed metrics. Never write article data or response bodies."""
    fields = (
        "status",
        "http_status",
        "error",
        "format",
        "received_at",
        "total",
        "accepted",
        "rejected",
        "unique_urls",
        "oldest_at",
        "latest_at",
        "last_1h_urls",
        "last_6h_urls",
        "last_24h_urls",
        "last_24h_active_hours",
        "last_24h_median_gap_seconds",
        "last_24h_max_gap_seconds",
    )
    counts = {key: {name: row[name] for name in fields} for key, row in report["sources"].items()}
    data = json.dumps({"checked_at": report["checked_at"], "sources": counts}, indent=2)
    when = time_of(report["checked_at"]).strftime("%Y%m%dT%H%M%S%fZ")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"{when}-{uuid4().hex}.json"
    pending = path.with_suffix(".tmp")
    try:
        pending.write_text(data, encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--live", action="store_true", required=True, help="Contact both registered feeds once"
    )
    parser.parse_args(argv)
    report = asyncio.run(measure())
    print(json.dumps(report, indent=2))
    try:
        path = _save_counts(report)
    except OSError:
        print("Unable to save counts in data/rss-probe. See stdout.", file=sys.stderr)
        return 2
    print(f"Counts saved in data/rss-probe/{path.name}", file=sys.stderr)
    return int(any(row["status"] != "received" for row in report["sources"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
