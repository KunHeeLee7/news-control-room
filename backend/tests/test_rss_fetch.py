"""Test feed transport with synthetic streams. No DNS, website or model access."""

import asyncio
from dataclasses import replace

import httpx
import pytest

from app import rss_fetch as fetch
from app.rss_sources import SOURCES


class Body(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks
        self.reads = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.reads += 1
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    async def aclose(self):
        self.closed = True


def run(handler, key="cdw", enabled=frozenset({"cdw"})):
    return asyncio.run(fetch.fetch_feed(key, enabled=enabled, transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("key", ["cdw", "fed_bcreg"])
def test_one_request_only_for_the_registered_feed(key):
    seen = []
    data = b"<rss><link>https://capitaldatawire.com/stories/example</link></rss>"
    body = Body(data[:6], data[6:])

    def serve(request):
        seen.append((request.method, str(request.url)))
        assert request.headers["accept-encoding"] == "identity"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert all(0 < t <= fetch.TOTAL_SECONDS for t in request.extensions["timeout"].values())
        return httpx.Response(
            200, headers={"ETag": '"one"', "Content-Type": "application/rss+xml"}, stream=body
        )

    result = run(serve, key, {key})
    assert seen == [("GET", SOURCES[key].feed_url)]
    assert body.closed and result.status_code == 200 and result.body == data
    assert result.etag == '"one"' and "stories/example" not in repr(result)


@pytest.mark.parametrize(
    "key", ["cdw", "bls_cpi", "https://capitaldatawire.com/feeds/main.rss", "other"]
)
def test_disabled_and_unregistered_keys_never_reach_transport(key):
    with pytest.raises(fetch.FetchError, match="^not_allowed$"):
        run(lambda _: pytest.fail("unexpected request"), key, set() if key == "cdw" else {key})


@pytest.mark.parametrize(
    "url",
    [
        "http://capitaldatawire.com/feeds/main.rss",
        "https://other.example/feeds/main.rss",
        "https://user@capitaldatawire.com/feeds/main.rss",
        "https://capitaldatawire.com:8443/feeds/main.rss",
    ],
)
def test_invalid_configuration_fails_before_io(monkeypatch, url):
    source = replace(SOURCES["cdw"], feed_url=url)
    monkeypatch.setattr(fetch, "source_for", lambda *args, **kwargs: source)
    with pytest.raises(fetch.FetchError, match="^invalid_url$"):
        run(lambda _: pytest.fail("unexpected request"))


@pytest.mark.parametrize(
    "status,location",
    [
        (301, "/stories/example"),
        (302, "https://other.example/feed"),
        (303, "http://capitaldatawire.com/feeds/main.rss"),
        (307, "//other.example/feed"),
        (308, SOURCES["fed_bcreg"].feed_url),
    ],
)
def test_never_follow_redirects_or_read_their_body(status, location):
    stream = Body(b"unwanted")
    calls = []

    def serve(request):
        calls.append(str(request.url))
        return httpx.Response(status, headers={"Location": location}, stream=stream)

    with pytest.raises(fetch.FetchError, match="^redirect$"):
        run(serve)
    assert calls == [SOURCES["cdw"].feed_url] and not stream.reads and stream.closed


@pytest.mark.parametrize("status", [204, 206, 304, 403, 404, 429, 503])
def test_non_200_only_passes_status_and_selected_metadata(status):
    stream = Body(b"unwanted")
    headers = {"Retry-After": "120", "ETag": '"one"', "Set-Cookie": "private=value"}
    result = run(lambda _: httpx.Response(status, headers=headers, stream=stream))
    assert result.status_code == status and result.body is None
    assert result.retry_after == "120" and result.etag == '"one"'
    assert stream.closed and not stream.reads and "private" not in repr(result)


@pytest.mark.parametrize(
    "headers,code",
    [
        ({"Content-Length": str(fetch.MAX_BYTES + 1)}, "too_large"),
        ({"Content-Length": "9" * 5000}, "too_large"),
        ({"Content-Length": "-1"}, "invalid_length"),
        ({"Content-Length": "1,2"}, "invalid_length"),
        ({"Content-Encoding": "gzip"}, "unsupported_encoding"),
        ({"Content-Type": "text/html; charset=utf-8"}, "unexpected_content"),
        ({"Content-Type": "application/json"}, "unexpected_content"),
        ({"Content-Type": "image/png"}, "unexpected_content"),
    ],
)
def test_reject_headers_before_reading(headers, code):
    stream = Body(b"unused")
    with pytest.raises(fetch.FetchError) as exc:
        run(lambda _: httpx.Response(200, headers=headers, stream=stream))
    assert exc.value.code == code and not stream.reads and stream.closed


@pytest.mark.parametrize("headers", [{}, {"Content-Length": "1"}])
def test_actual_stream_size_is_enforced_even_if_length_is_missing_or_wrong(monkeypatch, headers):
    monkeypatch.setattr(fetch, "MAX_BYTES", 5)
    stream = Body(b"123", b"456", b"never read")
    with pytest.raises(fetch.FetchError, match="^too_large$"):
        run(lambda _: httpx.Response(200, headers=headers, stream=stream))
    assert stream.reads == 2 and stream.closed


@pytest.mark.parametrize(
    "mime", ["application/rss+xml", "application/atom+xml", "application/xml", "TEXT/XML; charset=utf-8"]
)
def test_xml_media_types_pass_bytes_unchanged(mime):
    data = b"<feed/>"
    result = run(lambda _: httpx.Response(200, headers={"Content-Type": mime}, content=data))
    assert result.body == data


def test_exact_limit_is_allowed_and_one_extra_byte_fails():
    data = b"x" * fetch.MAX_BYTES
    result = run(
        lambda _: httpx.Response(200, headers={"Content-Length": str(len(data))}, stream=Body(data))
    )
    assert result.body == data
    with pytest.raises(fetch.FetchError, match="^too_large$"):
        run(lambda _: httpx.Response(200, stream=Body(data, b"x")))


@pytest.mark.parametrize(
    "data,headers,code",
    [
        (b"", {}, "empty_response"),
        (b" \n", {}, "empty_response"),
        (b"123", {"Content-Length": "4"}, "invalid_length"),
    ],
)
def test_empty_or_truncated_response(data, headers, code):
    with pytest.raises(fetch.FetchError) as exc:
        run(lambda _: httpx.Response(200, headers=headers, stream=Body(data)))
    assert exc.value.code == code


@pytest.mark.parametrize(
    "error,code",
    [
        (httpx.ConnectTimeout, "timeout"),
        (httpx.ReadTimeout, "timeout"),
        (httpx.ConnectError, "network"),
    ],
)
def test_transport_error_is_reported_without_leaking_body_or_underlying_message(error, code):
    stream = Body(b"partial", error("private details"))
    with pytest.raises(fetch.FetchError) as exc:
        run(lambda _: httpx.Response(200, stream=stream))
    assert str(exc.value) == code and stream.closed


def test_total_deadline_cancels_a_stalled_stream(monkeypatch):
    class Stalled(Body):
        async def __aiter__(self):
            yield b"partial"
            await asyncio.sleep(5)

    monkeypatch.setattr(fetch, "TOTAL_SECONDS", 0.05)
    stream = Stalled()
    with pytest.raises(fetch.FetchError, match="^timeout$"):
        run(lambda _: httpx.Response(200, stream=stream))
    assert stream.closed
