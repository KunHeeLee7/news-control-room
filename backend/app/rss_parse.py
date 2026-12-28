"""Parse a bounded, reviewed RSS/Atom response into title metadata only."""

import html
import re
from collections import Counter
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Literal
from xml.etree import ElementTree as ET

from .db import stamp, time_of
from .rss_fetch import MAX_BYTES
from .rss_sources import Source, Use, source_for

ATOM = "{http://www.w3.org/2005/Atom}"
# Only public story slugs and Board banking releases. The entire remaining path must match.
ARTICLE_SUFFIX = {
    "cdw": re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*/?"),
    "fed_bcreg": re.compile(r"[0-9]{8}[a-z]\.htm"),
}
# The standard date readers otherwise normalize invalid minutes and ignore trailing text.
RSS_DATE = re.compile(
    r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s+)?\d{1,2}\s+[A-Z]{3}\s+\d{4}\s+"
    r"\d{1,2}:\d{2}(?::\d{2})?\s+(?:[A-Z]{1,5}|[+-](?:[01]\d|2[0-3])[0-5]\d)",
    re.ASCII | re.IGNORECASE,
)
ATOM_DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII | re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Headline:
    source_key: str
    publisher: str
    item_id: str
    title: str
    url: str
    published_at: str
    updated_at: str | None
    received_at: str


@dataclass(frozen=True, slots=True)
class ParsedFeed:
    format: Literal["rss", "atom"]
    items: tuple[Headline, ...]
    rejected: dict[str, int]


class FeedParseError(ValueError):
    """The document cannot be used, even if some entries looked valid."""


class _BadItem(ValueError):
    """A single unusable item. Only the reason code is retained."""


class _FeedTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        # Reject the declaration before processing any internal or external entities.
        raise FeedParseError("invalid_xml")


def _entries(raw: bytes):
    if len(raw) > MAX_BYTES:
        raise FeedParseError("too_large")
    try:
        root = ET.fromstring(raw, parser=ET.XMLParser(target=_FeedTree()))
    except (ET.ParseError, ValueError, LookupError):
        raise FeedParseError("invalid_xml") from None
    if root.tag == ATOM + "feed":
        return "atom", root.findall(ATOM + "entry")
    if root.tag == "rss" and len(root.findall("channel")) == 1:
        return "rss", root.findall("channel/item")
    raise FeedParseError("wrong_feed")


def _text(node: ET.Element, tag: str, error: str) -> str:
    fields = node.findall(tag)
    if not fields:
        return ""
    if len(fields) != 1 or len(fields[0]):
        raise _BadItem(error)
    return (fields[0].text or "").strip()


def _date(text: str, *, atom: bool, error: str) -> datetime:
    if not (ATOM_DATE if atom else RSS_DATE).fullmatch(text):
        raise _BadItem(error)
    try:
        dt = datetime.fromisoformat(text.upper()) if atom else parsedate_to_datetime(text)
        return time_of(dt)
    except (ValueError, OverflowError):
        raise _BadItem(error) from None


def _article_url(node: ET.Element, atom: bool, key: str, source: Source) -> str:
    if atom:
        links = [
            link.get("href", "").strip()
            for link in node.findall(ATOM + "link")
            if link.get("rel", "alternate") == "alternate"
            and link.get("type", "text/html").lower() in {"text/html", "application/xhtml+xml"}
        ]
        if len(links) != 1:
            raise _BadItem("invalid_link")
        url = links[0]
    else:
        url = _text(node, "link", "invalid_link")
    prefix = f"https://{source.article_host}{source.article_path_prefix}"
    suffix = ARTICLE_SUFFIX.get(key)
    if not url.startswith(prefix) or suffix is None or not suffix.fullmatch(url[len(prefix) :]):
        raise _BadItem("invalid_link")
    return url


def _headline(node: ET.Element, atom: bool, key: str, source: Source, received: datetime) -> Headline:
    title = _text(node, ATOM + "title" if atom else "title", "invalid_title")
    title = " ".join(title.split())
    # A financial comparison such as "EPS < Forecast" is plain text.
    if not title or re.search(r"<[/!?A-Za-z]", html.unescape(title)):
        raise _BadItem("invalid_title")
    url = _article_url(node, atom, key, source)
    item_id = _text(node, ATOM + "id" if atom else "guid", "invalid_id")
    if atom and not item_id:
        raise _BadItem("invalid_id")

    raw_date = _text(node, ATOM + "published" if atom else "pubDate", "invalid_published")
    published = _date(raw_date, atom=atom, error="invalid_published")
    if published > received:
        raise _BadItem("future_published")

    # RSS items may carry atom:updated. Feed-level dates never date an individual item.
    modified = _text(node, ATOM + "updated", "invalid_updated")
    updated = _date(modified, atom=True, error="invalid_updated") if modified else None
    if updated and not published <= updated <= received:
        raise _BadItem("invalid_updated")

    return Headline(
        source_key=key,
        publisher=source.publisher,
        item_id=item_id or url,  # RSS guid is optional. The link has already passed validation.
        title=title,
        url=url,
        published_at=stamp(published),
        updated_at=stamp(updated) if updated else None,
        received_at=stamp(received),
    )


def parse_feed(
    key: str,
    raw: bytes,
    *,
    received_at: str | datetime,
    enabled: AbstractSet[str] = frozenset(),
) -> ParsedFeed:
    """Keep valid entries in source order. Do not fetch, merge or persist articles."""
    source = source_for(key, Use.FETCH, enabled=enabled)
    if source is None:
        raise FeedParseError("not_allowed")
    # time_of(None) is the current clock, which would silently redate a replay.
    if not isinstance(received_at, (str, datetime)):
        raise TypeError("An explicit receipt timestamp is required")
    received = time_of(received_at)
    kind, nodes = _entries(raw)
    items = []
    rejected = Counter()
    for node in nodes:
        try:
            items.append(_headline(node, kind == "atom", key, source, received))
        except _BadItem as exc:
            rejected[str(exc)] += 1
    return ParsedFeed(kind, tuple(items), dict(rejected))
