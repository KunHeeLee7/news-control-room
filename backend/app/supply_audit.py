"""One-off counts only. No article bodies, contact details, database or model calls."""

import argparse
import hashlib
import json
import re
import time
from datetime import timedelta
from getpass import getpass
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx

from .db import LIVE, stamp, time_of
from .fed_feed import FeedError, _date, request_bytes

COMPANIES = {
    "AAPL": 320193,
    "MSFT": 789019,
    "NVDA": 1045810,
    "AMZN": 1018724,
    "GOOGL": 1652044,
    "META": 1326801,
    "TSLA": 1318605,
    "AMD": 2488,
    "AVGO": 1730168,
    "NFLX": 1065280,
}
FEEDS = {
    "NVDA-IR": "https://nvidianews.nvidia.com/cats/press_release.xml",
    "AMD-IR": "https://ir.amd.com/news-events/press-releases/rss",
    "BLS": "https://www.bls.gov/feed/bls_latest.rss",
}
FORMS = {"8-K", "8-K/A", "10-K", "10-K/A", "10-Q", "10-Q/A"}


def submissions(raw, ticker):
    doc = json.loads(raw)
    if int(doc["cik"]) != COMPANIES[ticker] or ticker not in doc["tickers"]:
        raise FeedError("wrong_company")
    table = doc["filings"]["recent"]
    for number, form, accepted in zip(
        table["accessionNumber"], table["form"], table["acceptanceDateTime"], strict=True
    ):
        if not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", number) or not form:
            raise FeedError("invalid_filing")
        yield number, form, time_of(accepted)


def releases(raw, key):
    if re.search(rb"<!DOCTYPE|<!ENTITY|\x00", raw, re.IGNORECASE):
        raise FeedError("invalid_xml")
    root = ET.fromstring(raw)
    if root.tag != "rss" or not root.findtext("channel/title"):
        raise FeedError("wrong_feed")
    for row in root.findall("channel/item"):
        url = (row.findtext("link") or "").strip()
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https")
            or parts.netloc != urlsplit(FEEDS[key]).netloc
            or not parts.path.strip("/")
        ):
            raise FeedError("wrong_host")
        yield url, "rss", _date(row.findtext("pubDate") or "")


def summarize(rows, at, sec=False):
    records = {}
    for uid, form, dt in rows:
        if uid in records and records[uid] != (form, dt):
            raise FeedError("conflicting_id")
        records[uid] = (form, dt)
    if not records:
        raise FeedError("no_data")
    oldest = min(t for _, t in records.values())
    recent = [
        {
            "id": hashlib.sha256(uid.encode()).hexdigest(),
            "form": form if not sec or form in FORMS else "other",
            "time": stamp(t),
        }
        for uid, (form, t) in records.items()
        if at - timedelta(days=30) < t <= at
    ]
    return {
        "status": "ok",
        "unique": len(records),
        "oldest": stamp(oldest),
        "after_cutoff": sum(t > at for _, t in records.values()),
        "records": recent,
    }


def measure(client, at, contact, pause=time.sleep, sec_transport=None):
    out = {}
    for key, url in FEEDS.items():
        try:
            out[key] = summarize(releases(request_bytes(client, url, time_of), key), at)
        except (httpx.HTTPError, FeedError, ValueError, KeyError, TypeError, ET.ParseError) as e:
            out[key] = {"status": e.code if isinstance(e, FeedError) else type(e).__name__}
    if not contact:
        return out
    if not re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", contact):
        raise ValueError("invalid contact")
    stop = False
    for key, cik in COMPANIES.items():
        if stop:
            out[key] = {"status": "not_requested"}
            continue
        url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
        try:
            pause(1)
            with httpx.Client(
                transport=sec_transport,
                trust_env=False,
                timeout=16,
                headers={"User-Agent": f"NewsControlRoom student project {contact}"},
            ) as sec_client:
                out[key] = summarize(submissions(request_bytes(sec_client, url, time_of), key), at, True)
        except (httpx.HTTPError, FeedError, ValueError, KeyError, TypeError, ET.ParseError) as e:
            out[key] = {"status": e.code if isinstance(e, FeedError) else type(e).__name__}
            stop = out[key]["status"] in ("http_403", "http_429", "http_503")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--sec", action="store_true", help="Also send a contact email to SEC only")
    args = p.parse_args()
    contact = getpass("SEC contact email (Enter to skip SEC): ").strip() if args.sec else ""
    at = time_of()
    with httpx.Client(
        timeout=16, trust_env=False, headers={"User-Agent": "NewsControlRoom/0.1 (academic RSS reader)"}
    ) as client:
        data = measure(client, at, contact)
    folder = LIVE.parent / "check62b" / at.strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    (folder / "counts.json").write_text(
        json.dumps({"utc": stamp(at), "sources": data}, indent=2), encoding="utf-8"
    )
    print(folder)
    for k, v in data.items():
        print(k, v["status"], "30d", len(v["records"]) if "records" in v else "-")
    return int(any(v["status"] != "ok" for v in data.values()))


if __name__ == "__main__":
    raise SystemExit(main())
