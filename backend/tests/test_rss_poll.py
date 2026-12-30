"""Source-local polling under a controlled clock. All HTTP traffic is synthetic."""

import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from app.rss_poll import FeedPoller
from app.rss_sources import SOURCES

START = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
CDW, FED = "cdw", "fed_bcreg"
ENABLED = {CDW, FED}
EMPTY = b"<rss><channel/></rss>"
FEED = b"""<rss><channel><item><title>Example</title>
<link>https://capitaldatawire.com/stories/test</link>
<pubDate>Mon, 28 Dec 2026 06:00:00 GMT</pubDate></item></channel></rss>"""


def reply(code=200, *, tag=None, wait=None, data=EMPTY):
    headers = {}
    if tag is not None:
        headers["ETag"] = tag
    if wait is not None:
        headers["Retry-After"] = wait
    return httpx.Response(code, headers=headers, content=data if code == 200 else b"")


class Rig:
    def __init__(self, *responses):
        self.now = START
        self.poller = FeedPoller(clock=lambda: self.now)
        self.calls = []
        self.feeds = []
        self.responses = iter(responses)

    def serve(self, request):
        self.calls.append((str(request.url), request.headers.get("if-none-match")))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response

    def at(self, seconds, key=CDW, *, enabled=ENABLED, accept=None):
        self.now = START + timedelta(seconds=seconds)
        return asyncio.run(
            self.poller.poll(
                key,
                enabled=enabled,
                accept=accept or self.feeds.append,
                transport=httpx.MockTransport(self.serve),
            )
        )


@pytest.mark.parametrize("tag", ['"version-1"', 'W/"version-1"', '""'])
def test_etag_304_and_exact_due_boundary(tag):
    rig = Rig(reply(tag=tag, data=FEED), reply(304), reply(304))
    initial = rig.at(0)
    assert initial.status == "received" and initial.state.etag == tag
    assert initial.state.next_at == START + timedelta(minutes=5)
    assert rig.at(299.999999).status == "waiting"
    unchanged = rig.at(300)
    assert unchanged.status == "unchanged" and unchanged.http_status == 304
    assert unchanged.state.last_success_at == START + timedelta(minutes=5)
    assert unchanged.state.next_at == START + timedelta(minutes=10)
    assert rig.at(599).status == "waiting"
    assert rig.at(600).status == "unchanged"
    assert [t for _, t in rig.calls] == [None, tag, tag]
    assert len(rig.feeds) == 1 and rig.feeds[0].items[0].title == "Example"


def test_two_sources_have_independent_intervals_and_validators():
    rig = Rig(reply(tag='"a"'), reply(tag='"b"'), reply(304), reply(304))
    rig.at(0)
    rig.at(0, FED)
    assert rig.at(300).status == "unchanged"
    assert rig.at(899.999999, FED).status == "waiting"
    assert rig.at(900, FED).status == "unchanged"
    assert rig.calls == [
        (SOURCES[k].feed_url, t) for k, t in ((CDW, None), (FED, None), (CDW, '"a"'), (FED, '"b"'))
    ]


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("mode", ["seconds", "http-date"])
def test_retry_after_honored_without_delaying_other_source(status, mode):
    until = START + timedelta(hours=2)
    header = "7200" if mode == "seconds" else format_datetime(until, usegmt=True)
    rig = Rig(reply(status, wait=header), reply(), reply(), reply())
    failure = rig.at(0)
    assert failure.status == "retry" and failure.state.error == f"http_{status}"
    assert failure.state.next_at == until
    assert rig.at(0, FED).status == "received"
    assert rig.at(300).status == "waiting"
    assert rig.at(900, FED).status == "received"
    assert rig.at(7199.999999).status == "waiting"
    recovered = rig.at(7200)
    assert recovered.status == "received" and recovered.state.failures == 0
    assert recovered.state.error is None
    assert len(rig.calls) == 4


@pytest.mark.parametrize("header", [None, "0", "1", "-2", "bad", "1.5", "Tue, 01 Jan 2019 00:00:00 GMT"])
def test_missing_short_or_bad_retry_after_never_shortens_the_interval(header):
    rig = Rig(reply(429, wait=header))
    assert rig.at(0).state.next_at == START + timedelta(minutes=5)
    assert rig.at(299.999999).status == "waiting" and len(rig.calls) == 1


@pytest.mark.parametrize("key,delays", [(CDW, [5, 10, 20, 40, 60, 60]), (FED, [15, 30, 60, 60])])
def test_progressive_retry_ceiling_and_reset(key, delays):
    rig = Rig(*(reply(503) for _ in delays), reply(), reply(429))
    elapsed = 0
    for number, minutes in enumerate(delays, 1):
        result = rig.at(elapsed, key)
        elapsed += minutes * 60
        assert result.state.failures == number
        assert result.state.next_at == START + timedelta(seconds=elapsed)
        assert rig.at(elapsed - 1, key).status == "waiting"
    assert rig.at(elapsed, key).state.failures == 0
    elapsed += delays[0] * 60
    first = rig.at(elapsed, key)
    assert first.state.next_at == rig.now + timedelta(minutes=delays[0])


def test_forbidden_requires_explicit_review_and_does_not_affect_other_source():
    rig = Rig(reply(403), reply(), reply())
    assert rig.at(0).status == "review"
    assert rig.at(60, enabled={FED}).status == "disabled"
    assert rig.at(900, FED).status == "received"
    rig.poller.resume_after_review(FED)
    assert rig.at(86400).status == "review" and len(rig.calls) == 2
    rig.poller.resume_after_review(CDW)
    assert rig.at(86400).status == "received"


def test_manual_review_does_not_bypass_the_minimum_interval_or_a_429():
    rig = Rig(reply(403), reply(429, wait="1800"))
    rig.at(0)
    rig.poller.resume_after_review(CDW)
    assert rig.at(299).status == "waiting"
    rig.at(300)
    rig.poller.resume_after_review(CDW)
    assert rig.at(2099).status == "waiting" and len(rig.calls) == 2


@pytest.mark.parametrize(
    "header", ["*", "bad", '"a", "b"', '"bad\r\nother: 1"', '"a b"', '"' + "x" * 5000 + '"']
)
def test_invalid_validator_is_never_replayed(header):
    rig = Rig(reply(tag=header), reply())
    assert rig.at(0).state.etag is None
    rig.at(300)
    assert [v for _, v in rig.calls] == [None, None]


def test_missing_etag_on_new_200_drops_the_old_validator():
    rig = Rig(reply(tag='"old"'), reply(), reply())
    rig.at(0)
    rig.at(300)
    rig.at(600)
    assert [v for _, v in rig.calls] == [None, '"old"', None]


def test_unconditional_304_is_not_evidence_of_a_prior_success():
    rig = Rig(reply(304, tag='"unsolicited"'), reply())
    result = rig.at(0)
    assert result.status == "retry" and result.state.last_success_at is None
    assert not rig.feeds and result.state.etag is None
    assert rig.at(300).status == "received"


@pytest.mark.parametrize(
    "failure,code",
    [
        (httpx.ReadTimeout("timeout"), "timeout"),
        (httpx.ConnectError("network"), "network"),
        (reply(200, data=b"<rss>", tag='"broken"'), "invalid_xml"),
        (reply(503, tag='"error"'), "http_503"),
        (reply(500), "http_500"),
    ],
)
def test_failed_poll_never_advances_validator_and_304_can_recover(failure, code):
    rig = Rig(reply(tag='"old"', data=FEED), failure, reply(304))
    rig.at(0)
    failed = rig.at(300)
    assert failed.status == "retry" and failed.state.error == code
    assert failed.state.last_success_at == START and failed.state.etag == '"old"'
    assert rig.at(599).status == "waiting"
    recovered = rig.at(600)
    assert recovered.status == "unchanged" and recovered.state.failures == 0
    assert recovered.state.error is None and len(rig.feeds) == 1
    assert rig.calls[-1][1] == '"old"'


def test_failed_handoff_does_not_advance_success_or_validator():
    def fail(_feed):
        raise OSError("simulated rejection")

    rig = Rig(reply(tag='"old"'), reply(tag='"new"'), reply(tag='"new"'))
    rig.at(0)
    result = rig.at(300, accept=fail)
    assert result.state.error == "handoff" and result.state.last_success_at == START
    assert rig.at(301).status == "waiting"
    assert rig.at(600).state.etag == '"new"'
    assert rig.calls[-1][1] == '"old"'


def test_deferred_future_item_gets_an_unconditional_retry():
    future = FEED.replace(b"06:00:00", b"06:01:00")
    rig = Rig(reply(data=future, tag='"same"'), reply(data=future, tag='"same"'))
    assert rig.at(0).state.etag is None
    assert rig.at(300).status == "received"
    assert rig.calls[-1][1] is None and len(rig.feeds[-1].items) == 1


def test_all_rejected_is_not_a_successful_empty_feed():
    bad = FEED.replace(b"capitaldatawire.com", b"example.org")
    rig = Rig(reply(tag='"ok"'), reply(data=bad, tag='"bad"'), reply(data=FEED, tag='"valid"'))
    rig.at(0)
    rejected = rig.at(300)
    assert rejected.status == "retry" and rejected.state.error == "no_valid_items"
    assert rejected.rejected == {"invalid_link": 1}
    assert rejected.state.last_success_at == START and rejected.state.etag == '"ok"'
    assert len(rig.feeds) == 1 and not rig.feeds[0].items
    assert rig.at(600).state.etag == '"valid"'
    assert rig.calls[-1][1] == '"ok"'


def test_partial_batch_returns_valid_items_but_rechecks_deferred_entries():
    future = FEED.replace(b"06:00:00", b"06:01:00").replace(b"/stories/test", b"/stories/next")
    mixed = FEED.removesuffix(b"</channel></rss>") + future.removeprefix(b"<rss><channel>")
    rig = Rig(reply(data=mixed, tag='"same"'), reply(data=mixed, tag='"same"'))
    partial = rig.at(0)
    assert partial.status == "received" and partial.rejected == {"future_published": 1}
    assert len(rig.feeds[0].items) == 1 and partial.state.etag is None
    assert rig.at(300).state.etag == '"same"'
    assert len(rig.feeds[1].items) == 2 and rig.calls[1][1] is None


@pytest.mark.parametrize(
    "date",
    [
        "Mon Dec 28 10:00:00 2026",
        "Monday, 28-Dec-26 10:00:00 GMT",
        "Mon, 28 Dec 2026 10:00:00 GMT",
    ],
)
def test_http_date_variants_use_utc(date):
    rig = Rig(reply(429, wait=date))
    assert rig.at(0).state.next_at == START + timedelta(hours=4)


@pytest.mark.parametrize("header", ["Mon, 28 Dec 2026 10:00:00 GMT junk", "9" * 5000])
def test_malformed_or_unrepresentable_delay_cannot_hold_a_source_forever(header):
    rig = Rig(reply(503, wait=header))
    assert rig.at(0).state.next_at == START + timedelta(minutes=5)


def test_cancellation_releases_only_the_inflight_guard():
    async def scenario():
        rig = Rig()
        started = asyncio.Event()

        async def blocked(_request):
            started.set()
            await asyncio.Event().wait()

        async def request(handler):
            return await rig.poller.poll(
                CDW, enabled=ENABLED, accept=rig.feeds.append, transport=httpx.MockTransport(handler)
            )

        task = asyncio.create_task(request(blocked))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert (await request(lambda _: pytest.fail("early retry"))).status == "waiting"
        rig.now += timedelta(minutes=5)
        assert (await request(lambda _: reply())).status == "received"

    asyncio.run(scenario())


def test_disabled_and_unregistered_sources_never_issue_requests():
    rig = Rig(reply(), reply())
    assert rig.at(0, enabled=set()).status == "disabled"
    assert rig.at(0, "unknown", enabled={"unknown"}).status == "disabled"
    rig.at(0)
    assert rig.at(300, enabled=set()).status == "disabled"
    assert rig.at(301).status == "received" and len(rig.calls) == 2


def test_slow_source_never_blocks_a_neighbor_or_allows_an_overlapping_poll():
    async def scenario():
        rig = Rig()
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def serve(request):
            calls.append(str(request.url))
            if str(request.url) == SOURCES[CDW].feed_url:
                entered.set()
                await release.wait()
                return reply(503, wait="600")
            return reply()

        async def poll(key):
            return await rig.poller.poll(
                key, enabled=ENABLED, accept=rig.feeds.append, transport=httpx.MockTransport(serve)
            )

        task = asyncio.create_task(poll(CDW))
        await asyncio.wait_for(entered.wait(), 1)
        try:
            assert (await poll(CDW)).status == "busy"
            assert (await asyncio.wait_for(poll(FED), 1)).status == "received"
            rig.now += timedelta(seconds=10)
        finally:
            release.set()
        result = await task
        assert result.state.next_at == START + timedelta(seconds=610)
        assert len(calls) == 2

    asyncio.run(scenario())
