"""Per-source scheduling for one event loop. Polling never sleeps or persists data."""

import re
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx

from .db import time_of
from .rss_coverage import Coverage
from .rss_fetch import FetchError, fetch_feed
from .rss_parse import FeedParseError, ParsedFeed, parse_feed
from .rss_sources import Use, source_for

# Match the entire HTTP date first: the email parser alone accepts trailing junk.
_HTTP_DATE = re.compile(
    r"(?:[a-z]{3}, \d{2} [a-z]{3} \d{4}|[a-z]{6,9}, \d{2}-[a-z]{3}-\d{2})"
    r" \d{2}:\d{2}:\d{2} (?:GMT|UTC|[+-]0000)"
    r"|[a-z]{3} [a-z]{3} [ \d]\d \d{2}:\d{2}:\d{2} \d{4}",
    re.ASCII | re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PollState:
    next_at: datetime | None = None
    last_success_at: datetime | None = None
    etag: str | None = None
    failures: int = 0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class PollResult:
    status: Literal["disabled", "busy", "review", "waiting", "received", "unchanged", "retry"]
    state: PollState
    http_status: int | None = None
    rejected: dict[str, int] = field(default_factory=dict)
    coverage: Coverage | None = None


def _retry_after(value: str | None, now: datetime) -> datetime:
    """An invalid or past hint never shortens the local cooldown."""
    value = (value or "").strip()
    try:
        if value.isascii() and value.isdecimal():
            digits = value.lstrip("0") or "0"
            if len(digits) > 12:  # More seconds than a datetime can represent.
                return now
            return now + timedelta(seconds=int(digits))
        if _HTTP_DATE.fullmatch(value):
            instant = parsedate_to_datetime(value)
            # The legacy asctime form has no zone indicator but uses GMT in HTTP.
            return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)
    except (ValueError, OverflowError):
        pass
    return now


def _failed(
    previous: PollState,
    now: datetime,
    interval: timedelta,
    error: str,
    status: int | None = None,
    retry_after: str | None = None,
) -> PollResult:
    delay = min(interval * 2 ** min(previous.failures, 4), timedelta(hours=1))
    due = now + max(interval, delay)
    if status in (429, 503):
        due = max(due, _retry_after(retry_after, now))
    state = replace(previous, next_at=due, failures=previous.failures + 1, error=error)
    return PollResult("review" if status == 403 else "retry", state, status)


class FeedPoller:
    """Share one instance across sources and ticks. A key has at most one request in flight."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = time_of,
        initial: dict[str, PollState] | None = None,
        inspect_feed=False,
    ):
        self._clock = clock
        self._states = dict(initial or {})
        self._inspect = inspect_feed
        self._busy: set[str] = set()

    def resume_after_review(self, key: str) -> None:
        """Release only the 403 hold. Keep the existing not-before time."""
        state = self._states.get(key)
        if state and state.error == "http_403":
            self._states[key] = replace(state, error=None, failures=0)

    async def poll(
        self,
        key: str,
        *,
        enabled: AbstractSet[str] = frozenset(),
        accept: Callable[[ParsedFeed], None],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> PollResult:
        """Attempt one due request. The synchronous receiver must return only after accepting the feed."""
        previous = self._states.get(key, PollState())
        source = source_for(key, Use.FETCH, enabled=enabled)
        if source is None:
            return PollResult("disabled", previous)
        if key in self._busy:
            return PollResult("busy", previous)
        if previous.error == "http_403":
            return PollResult("review", previous)
        start = time_of(self._clock())
        if previous.next_at and start < previous.next_at:
            return PollResult("waiting", previous)

        interval = timedelta(minutes=source.interval_minutes)
        self._busy.add(key)
        # Cancellation or an unexpected caller exception must not enable an immediate second request.
        self._states[key] = replace(previous, next_at=start + interval)
        try:
            result = await self._attempt(key, enabled, previous, interval, accept, transport)
            self._states[key] = result.state
            return result
        finally:
            self._busy.discard(key)

    async def _attempt(self, key, enabled, previous, interval, accept, transport):
        try:
            reply = await fetch_feed(key, enabled=enabled, etag=previous.etag, transport=transport)
        except FetchError as exc:
            return _failed(previous, time_of(self._clock()), interval, exc.code)

        now = time_of(self._clock())
        status = reply.status_code
        if status == 304 and previous.etag:
            state = PollState(next_at=now + interval, last_success_at=now, etag=previous.etag)
            return PollResult("unchanged", state, status)
        if status != 200:
            return _failed(previous, now, interval, f"http_{status}", status, reply.retry_after)

        if source_for(key, Use.FETCH, enabled=enabled) is None:
            return PollResult("disabled", previous)
        try:
            coverage = Coverage() if self._inspect else None
            feed = parse_feed(
                key,
                reply.body,
                received_at=now,
                enabled=enabled,
                coverage=coverage,
                previous_success=previous.last_success_at,
            )
        except FeedParseError as exc:
            return _failed(previous, now, interval, str(exc), status)

        if feed.rejected and not feed.items:
            failure = _failed(previous, now, interval, "no_valid_items", status)
            return replace(failure, rejected=feed.rejected)

        try:
            accept(feed)
        except OSError:
            return _failed(previous, now, interval, "handoff", status)

        # Identical bytes may yield more items later, e.g. when publication time arrives.
        etag = None if feed.rejected else reply.etag
        state = PollState(next_at=now + interval, last_success_at=now, etag=etag)
        return PollResult("received", state, status, feed.rejected, coverage)
