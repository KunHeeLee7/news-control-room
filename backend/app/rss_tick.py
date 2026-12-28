"""Fixed, opt-in TickerTick discovery. Neither follow links nor persist article data."""

import asyncio
import html
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from urllib.parse import urlsplit

import httpx

from .db import time_of
from .rss_fetch import HEADERS, IO_SECONDS, MAX_BYTES, TOTAL_SECONDS
from .rss_poll import _retry_after
from .supply_audit import COMPANIES

ENDPOINT = "https://api.tickertick.com/feed"
BATCH = 150
INTERVAL = timedelta(minutes=5)
_SYMBOLS = tuple(COMPANIES) + ("GOOG",)
QUERIES = MappingProxyType(
    {
        "curated": "T:curated",
        "watch": "(or " + " ".join("tt:" + symbol.lower() for symbol in _SYMBOLS) + ")",
    }
)
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


class InvalidFeed(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Story:
    id: str
    published: datetime
    site: str
    title: str = field(repr=False)
    url: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Page:
    stories: tuple[Story, ...] = field(default=(), repr=False)
    rejected: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    status: int | None = None
    retry_at: datetime | None = None

    @property
    def received(self):
        return len(self.stories) + sum(self.rejected.values())


def _field(row, name, limit):
    value = row.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise InvalidFeed(name)
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value):
        raise InvalidFeed(name)
    return value.strip()


def _story(row, at):
    if not isinstance(row, dict):
        raise InvalidFeed("item")
    sid = _field(row, "id", 20)
    if not re.fullmatch(r"-?[0-9]{1,19}", sid) or not -(2**63) <= int(sid) < 2**63:
        raise InvalidFeed("id")
    when = row.get("time")
    if type(when) is not int or not 946684800000 <= when <= int(at.timestamp() * 1000):
        raise InvalidFeed("time")
    site = _field(row, "site", 253).lower()
    url = _field(row, "url", 2048)
    if not _DOMAIN.fullmatch(site) or site.endswith((".local", ".localhost", ".internal")):
        raise InvalidFeed("site")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise InvalidFeed("url") from None
    if (
        parts.scheme != "https"
        or not _DOMAIN.fullmatch(host)
        or not (host == site or host.endswith("." + site))
        or port not in (None, 443)
        or parts.username is not None
        or not parts.path.strip("/")
        or re.search(r'[\s\\<>"\x00-\x1f]', url)
    ):
        raise InvalidFeed("url")
    title = " ".join(html.unescape(_field(row, "title", 600)).split())
    if (
        not title
        or re.search(r"<[/!?A-Za-z]|\ufffd", title)
        or any(unicodedata.category(c) in ("Cf", "Cs", "Cc") for c in title)
    ):
        raise InvalidFeed("title")
    return Story(sid, datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=when), site, title, url)


def parse(raw: bytes, at: datetime) -> Page:
    if len(raw) > MAX_BYTES:
        raise InvalidFeed("size")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise InvalidFeed("json") from None
    items = data.get("stories") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > BATCH:
        raise InvalidFeed("schema")
    unique = {}
    disputed = set()
    rejected = Counter()
    at = time_of(at)
    for row in items:
        try:
            story = _story(row, at)
        except InvalidFeed as exc:
            rejected[str(exc)] += 1
            continue
        if story.id in disputed:
            rejected["conflict"] += 1
        elif story.id in unique and unique[story.id] != story:
            # The first occurrence is equally suspect. Do not let response order decide.
            disputed.add(story.id)
            del unique[story.id]
            rejected["conflict"] += 2
        elif story.id in unique:
            rejected["repeat"] += 1
        else:
            unique[story.id] = story
    return Page(
        tuple(unique.values()), dict(rejected), "no_valid_items" if items and not unique else None, 200
    )


async def _read(client, query, clock):
    status = None
    try:
        async with (
            asyncio.timeout(TOTAL_SECONDS),
            client.stream("GET", ENDPOINT, params={"q": query, "n": BATCH}) as response,
        ):
            status = response.status_code
            if status != 200:
                retry_at = None
                if status in (429, 503):
                    now = time_of(clock())
                    retry_at = max(
                        now + INTERVAL, _retry_after(response.headers.get("retry-after"), now)
                    )
                return Page(error=f"http_{status}", status=status, retry_at=retry_at)
            if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                raise InvalidFeed("encoding")
            mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
            # Some public JSON feeds explicitly serve plain text. Validate their schema too.
            if mime not in ("application/json", "text/plain"):
                raise InvalidFeed("mime")
            length = response.headers.get("content-length")
            if length is not None and (
                not re.fullmatch("[0-9]{1,10}", length) or int(length) > MAX_BYTES
            ):
                raise InvalidFeed("size")
            raw = bytearray()
            async for part in response.aiter_bytes():
                if len(raw) + len(part) > MAX_BYTES:
                    raise InvalidFeed("size")
                raw.extend(part)
            if length is not None and int(length) != len(raw):
                raise InvalidFeed("length")
            return parse(bytes(raw), clock())
    except InvalidFeed as exc:
        return Page(error=str(exc), status=status)
    except (TimeoutError, httpx.TimeoutException):
        return Page(error="timeout", status=status)
    except httpx.HTTPError:
        return Page(error="network", status=status)


async def collect(*, transport=None, clock=time_of) -> dict[str, Page]:
    """One two-query poll. A provider-wide throttle or denial stops both queries."""
    pages = {}
    headers = {**HEADERS, "Accept": "application/json"}
    async with httpx.AsyncClient(
        headers=headers, transport=transport, trust_env=False, follow_redirects=False, timeout=IO_SECONDS
    ) as client:
        for key, query in QUERIES.items():
            if pages and pages["curated"].status in (401, 403, 429, 503):
                pages[key] = Page(error="provider_wait", retry_at=pages["curated"].retry_at)
            else:
                pages[key] = await _read(client, query, clock)
    return pages
