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
from .rss_coverage import Coverage, article_text
from .rss_fetch import MAX_BYTES
from .rss_sources import Source, Use, source_for

ATOM = "{http://www.w3.org/2005/Atom}"
# Only the reviewed final destinations under each publisher's own article prefix.
_JOURNAL = re.compile(
    r"(?:(?:international|midwest|national|southeast|east|southcentral|west)/)?"
    r"(?P<date>[0-9]{4}/[0-9]{2}/[0-9]{2})/[0-9]+\.htm"
)
# Observed only in Claims Journal's own RSS. No section or redirect under this path.
_CLAIMS_OTHER = re.compile(r"(?P<date>[0-9]{4}/[0-9]{2}/[0-9]{2})/[0-9]+\.htm")
ARTICLE_SUFFIX = {
    "insurance_journal": _JOURNAL,
    "claims_journal": _JOURNAL,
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
    publisher_time: str | None = None  # In-memory original, including publisher offset.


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
    if not valid_article(key, source, url):
        raise _BadItem("invalid_link")
    return url


def valid_article(key: str, source: Source, url: str) -> bool:
    prefix = f"https://{source.article_host}{source.article_path_prefix}"
    suffix = ARTICLE_SUFFIX.get(key)
    if key == "claims_journal" and not url.startswith(prefix):
        prefix = f"https://{source.article_host}/uncategorized/"
        suffix = _CLAIMS_OTHER
    match = suffix.fullmatch(url[len(prefix) :]) if suffix and url.startswith(prefix) else None
    if match is None:
        return False
    if suffix in (_JOURNAL, _CLAIMS_OTHER):
        try:
            datetime.fromisoformat(match["date"].replace("/", "-"))
        except ValueError:
            return False
    return True


def _headline(node: ET.Element, atom: bool, key: str, source: Source, received: datetime) -> Headline:
    title = _text(node, ATOM + "title" if atom else "title", "invalid_title")
    if not source.allows(Use.ATTRIBUTED_FEED):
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
        publisher_time=raw_date,
    )


def parse_feed(
    key: str,
    raw: bytes,
    *,
    received_at: str | datetime,
    enabled: AbstractSet[str] = frozenset(),
    coverage: Coverage | None = None,
    previous_success: datetime | None = None,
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
    ids, urls = set(), set()
    if coverage is not None and previous_success is not None:
        coverage.published_since_check = 0
    inspect = coverage is not None and key == "cdw" and kind == "rss" and source.allows(Use.READ_BODY)
    if coverage is not None and len(nodes) > 250:
        raise FeedParseError("too_many_items")
    for node in nodes:
        try:
            item = _headline(node, kind == "atom", key, source, received)
        except _BadItem as exc:
            rejected[str(exc)] += 1
            continue
        items.append(item)
        if coverage is not None:
            url = item.url.rstrip("/")
            repeat = item.item_id in ids or url in urls
            ids.add(item.item_id)
            urls.add(url)
            if repeat:
                coverage.repeated += 1
                continue
            # Never align independently filtered texts and titles by list position.
            body = article_text(node, item.url) if inspect else ""
            coverage.record(item, body, previous_success)
    return ParsedFeed(kind, tuple(items), dict(rejected))
