import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import rss_tick as tick

NOW = datetime(2026, 12, 28, 18, tzinfo=UTC)
ROW = {
    "id": "-9223372036854775808",
    "time": int(NOW.timestamp() * 1000),
    "site": "paper.com",
    "url": "https://us.paper.com/a",
    "title": "Company A &amp; B",
    "description": "private contents",
}


def run(reply):
    called = []

    def handle(request):
        assert str(request.url).split("?")[0] == tick.ENDPOINT
        assert "authorization" not in request.headers
        called.append(dict(request.url.params))
        val = reply[len(called) - 1]
        if isinstance(val, Exception):
            raise val
        return val

    return asyncio.run(tick.collect(transport=httpx.MockTransport(handle), clock=lambda: NOW)), called


def test_fixed_requests_and_no_article_followup():
    pages, calls = run(
        [httpx.Response(200, json={"stories": [ROW]}), httpx.Response(200, json={"stories": []})]
    )
    assert len(calls) == 2 and calls[0] == {"q": "T:curated", "n": "150"}
    assert set(calls[1]["q"][4:-1].split()) == {"tt:" + t.lower() for t in [*tick.COMPANIES, "GOOG"]}
    assert len(tick.COMPANIES) == 10
    (s,) = pages["curated"].stories
    assert s.published == NOW and s.id == ROW["id"] and s.title == "Company A & B"
    assert not hasattr(s, "description") and "Company" not in repr(s)
    assert pages["watch"].received == 0 and pages["watch"].error is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", 123),
        ("id", str(2**63)),
        ("id", "-1.0"),
        ("time", True),
        ("time", ROW["time"] + 1),
        ("time", ROW["time"] // 1000),
        ("title", "<a>"),
        ("title", "&#x202e;bad"),
        ("title", " "),
        ("title", "x" * 601),
        ("site", "badpaper.com"),
        ("url", "https://badpaper.com/a"),
        ("url", "https://user@paper.com/a"),
        ("url", "https://paper.com:9000/a"),
        ("url", "https://["),
        ("url", "http://paper.com/a"),
        ("url", "https://paper.com/a\\b"),
        ("url", "https://127.0.0.1/a"),
    ],
)
def test_safely_excludes_malformed_row(field, value):
    page = tick.parse(
        json.dumps(
            {
                "stories": [
                    {**ROW, field: value},
                    ROW,
                    ROW,
                    {**ROW, "title": "conflict"},
                    {**ROW, "id": "5"},
                ]
            }
        ).encode(),
        NOW,
    )
    assert [s.id for s in page.stories] == ["5"] and page.received == 5
    assert page.rejected == {field if field != "site" else "url": 1, "repeat": 1, "conflict": 2}


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_stop_provider(status):
    pages, calls = run([httpx.Response(status, headers={"Retry-After": "1200"})])
    assert len(calls) == 1 and pages["watch"].error == "provider_wait"
    if status in (429, 503):
        assert pages["watch"].retry_at == NOW + timedelta(minutes=20)


@pytest.mark.parametrize(
    "reply,code",
    [
        (httpx.ConnectError("secret"), "network"),
        (httpx.ReadTimeout("secret"), "timeout"),
        (httpx.Response(302, headers={"Location": "https://example.org"}), "http_302"),
        (httpx.Response(200, html="<html>"), "mime"),
        (httpx.Response(200, text="bad"), "json"),
        (httpx.Response(200, json={"stories": {}}), "schema"),
        (httpx.Response(200, json={"stories": [None]}), "no_valid_items"),
        (httpx.Response(200, json={"stories": [None] * 151}), "schema"),
        (httpx.Response(200, json={}, headers={"Content-Length": "1"}), "length"),
        (httpx.Response(200, json={}, headers={"Content-Length": "3000000"}), "size"),
    ],
)
def test_errors_are_isolated(reply, code):
    pages, calls = run([reply, httpx.Response(200, json={"stories": [ROW]})])
    assert len(calls) == 2 and pages["curated"].error == code
    assert "secret" not in repr(pages)
    assert pages["watch"].received == 1
