"""One bounded GET of a reviewed RSS feed. No retries, article requests or parsing."""

import asyncio
import re
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field

import httpx

from .rss_sources import Use, source_for

MAX_BYTES = 2_000_000
TOTAL_SECONDS = 20
IO_SECONDS = 10
FEED_TYPES = ("application/rss+xml", "application/atom+xml", "application/xml", "text/xml")
HEADERS = {
    "User-Agent": "NewsControlRoom/0.1 (academic RSS reader)",
    "Accept": ", ".join(FEED_TYPES),
    "Accept-Encoding": "identity",
}


class FetchError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class FeedResponse:
    status_code: int
    body: bytes | None = field(repr=False)
    etag: str | None = None
    retry_after: str | None = None


def _etag(value: str | None) -> str | None:
    """Only replay a single bounded, quoted HTTP entity tag."""
    if value and re.fullmatch(r'(?:W/)?"[\x21\x23-\x7e]{0,1024}"', value):
        return value
    return None


async def _read_body(response: httpx.Response) -> bytes:
    # Avoid automatic expansion of compressed data before enforcing the size limit.
    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise FetchError("unsupported_encoding")
    mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    # A missing type is left for the XML parser. Never trust a type as proof of valid XML.
    if mime and mime not in FEED_TYPES:
        raise FetchError("unexpected_content")

    declared = response.headers.get("content-length")
    length = None
    if declared is not None:
        if not declared.isascii() or not declared.isdecimal():
            raise FetchError("invalid_length")
        digits = declared.lstrip("0") or "0"
        if len(digits) > len(str(MAX_BYTES)) or int(digits) > MAX_BYTES:
            raise FetchError("too_large")
        length = int(digits)

    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > MAX_BYTES:
            raise FetchError("too_large")
        data.extend(chunk)
    if length is not None and len(data) != length:
        raise FetchError("invalid_length")
    if not data.strip():
        raise FetchError("empty_response")
    return bytes(data)


async def fetch_feed(
    key: str,
    *,
    enabled: AbstractSet[str] = frozenset(),
    etag: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FeedResponse:
    """Return bytes only for a complete HTTP 200. Other statuses carry metadata only."""
    source = source_for(key, Use.FETCH, enabled=enabled)
    if source is None:
        raise FetchError("not_allowed")
    try:
        url = httpx.URL(source.feed_url)
        if (
            url.scheme != "https"
            or url.host != source.article_host
            or url.userinfo
            or url.port is not None
        ):
            raise FetchError("invalid_url")
        headers = HEADERS.copy()
        if validator := _etag(etag):
            headers["If-None-Match"] = validator
        # The outer deadline also covers streams that keep making slow progress.
        async with (
            asyncio.timeout(TOTAL_SECONDS),
            httpx.AsyncClient(
                headers=headers,
                timeout=IO_SECONDS,
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.is_redirect and response.status_code != 304:
                raise FetchError("redirect")
            return FeedResponse(
                status_code=response.status_code,
                body=await _read_body(response) if response.status_code == 200 else None,
                etag=_etag(response.headers.get("etag")),
                retry_after=response.headers.get("retry-after"),
            )
    except httpx.InvalidURL:
        raise FetchError("invalid_url") from None
    except (httpx.TimeoutException, TimeoutError):
        raise FetchError("timeout") from None
    except httpx.RequestError:
        raise FetchError("network") from None
