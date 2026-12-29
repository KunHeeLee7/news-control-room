"""7.0-E. One CDW main-feed read, in-memory body statistics only. No model or DB."""

import argparse
import asyncio
import json
from collections import Counter
from html.parser import HTMLParser

from . import rss_fetch, rss_parse
from .db import time_of
from .rss_sources import Use, source_for


class _Text(HTMLParser):
    """Skip non-article containers. No scripts, links, or embedded media are fetched."""

    SKIP = frozenset(
        {
            "nav",
            "script",
            "style",
            "aside",
            "template",
            "noscript",
            "footer",
            "form",
            "figure",
            "iframe",
            "header",
        }
    )

    def __init__(self):
        super().__init__()
        self.ignored = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.ignored.append(tag)
        elif tag in ("p", "br", "div", "li", "h2", "h3"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.ignored and tag == self.ignored[-1]:
            self.ignored.pop()
        if tag in ("p", "div", "li"):
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def description(node):
    fields = node.findall("description")
    if len(fields) != 1 or len(fields[0]):
        return ""
    parser = _Text()
    try:
        parser.feed(fields[0].text or "")
        parser.close()
    except (ValueError, AssertionError):
        return ""
    return "" if parser.ignored else " ".join("".join(parser.parts).split())


def measure(raw, now):
    source = source_for("cdw", Use.FETCH, enabled={"cdw"})
    if source is None:
        raise rss_parse.FeedParseError("not_allowed")
    kind, nodes = rss_parse._entries(raw)
    if kind != "rss" or len(nodes) > 100:
        raise rss_parse.FeedParseError("wrong_feed")
    # Validate the address on the same XML node as its description, including
    # when one entry is rejected. Never join a filtered list by position.
    rejects = Counter()
    lengths = {}
    for node in nodes:
        try:
            headline = rss_parse._headline(node, False, "cdw", source, now)
        except rss_parse._BadItem as exc:
            rejects[str(exc)] += 1
            continue
        if headline.url in lengths:
            rejects["repeat"] += 1
            continue
        text = description(node)
        if not text:
            rejects["empty_body"] += 1
            continue
        lengths[headline.url] = len(text)
    return {
        "source": "cdw",
        "items": len(nodes),
        "descriptions": len(lengths),
        "rejected": dict(rejects),
        "chars": sum(lengths.values()),
        "full_text_confirmed": None,
    }


async def collect():
    try:
        result = await rss_fetch.fetch_feed("cdw", enabled=frozenset({"cdw"}))
        if result.status_code != 200 or not result.body:
            return {"error": f"http_{result.status_code}"}
        return measure(result.body, time_of())
    except (rss_fetch.FetchError, rss_parse.FeedParseError) as exc:
        return {"error": exc.code if isinstance(exc, rss_fetch.FetchError) else str(exc)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true", required=True)
    parser.parse_args()
    report = asyncio.run(collect())
    print(json.dumps(report))
    raise SystemExit(2 if "error" in report else 0)
