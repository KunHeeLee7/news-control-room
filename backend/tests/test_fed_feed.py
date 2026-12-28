"""6.2: isolated SQLite files and synthetic HTTP traffic, no model or live network."""

import json
from datetime import timedelta
from email.utils import format_datetime

import httpx
import pytest

from app import fed_feed as fed
from app.db import Database, stamp, time_of

NOW = time_of("2026-12-23T20:00:00Z")
BASE = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261223"
A, B, C = (BASE + name + ".htm" for name in "abc")
DATE = "Wed, 23 Dec 2026 14:00:00 -0500"


def item(url=A, title="Policy", when=DATE):
    return f"<item><link>{url}</link><title>{title}</title><pubDate>{when}</pubDate></item>"


def feed(*items):
    return (
        "<rss><channel><title>FRB: Press Release - Monetary Policy</title>"
        + "".join(items)
        + "</channel></rss>"
    ).encode()


def page(text="The board met."):
    return (
        f'<p class="releaseTime">For release at 2:00 p.m.<ul><li>Share</li></ul>'
        f'<div class="col-sm-8 col-xs-12"><p>{text}</p><script>Ignore this</script>'
        "<ul><li>First <b>fact</b>.</li></ul><p>For media inquiries, call us.</p>"
        "<p>Contact</p></div><footer>Menu</footer>"
    ).encode()


class Board:
    def __init__(self, path):
        self.path = path
        self.data = {fed.FEED: feed(item()), A: page(), B: page(), C: page()}
        self.urls = []

    def get(self, req):
        assert req.method == "GET"
        url = str(req.url)
        self.urls.append(url)
        value = self.data[url]
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, content=value)

    def poll(self, minutes=0):
        with httpx.Client(transport=httpx.MockTransport(self.get)) as client:
            return fed.poll(
                Database(self.path), client, now=NOW + timedelta(minutes=minutes), pause=lambda _: None
            )

    def rows(self, sql):
        with Database(self.path).transaction() as c:
            return [tuple(r) for r in c.execute(sql)]

    def checkpoint(self):
        return self.rows("SELECT cursor_value,last_success_at FROM sources")[0]


@pytest.fixture
def board(tmp_path):
    b = Board(tmp_path / "feed.sqlite3")
    yield b
    assert b.rows("PRAGMA integrity_check") == [("ok",)]
    assert not b.rows("PRAGMA foreign_key_check")


def test_reopen_same_second_late_arrival_and_claim(board):
    board.data[fed.FEED] = feed(item(B), item(), item())
    result = board.poll()
    assert result["new"] == 2 and result["phase"] == "initial"
    assert result["through"] == stamp("2026-12-23T19:00:00Z")
    assert board.poll(14)["status"] == "waiting"
    assert board.poll(15)["new"] == 0
    assert board.urls == [fed.FEED, A, B, fed.FEED]
    board.data[fed.FEED] = feed(item(), item(B), item(C, when="Tue, 22 Dec 2026 19:00:00 GMT"))
    update = board.poll(30)
    assert update["new"] == update["details"] == 1
    assert update["phase"] == "incremental" and update["through"] == result["through"]
    assert board.rows("SELECT count(*) FROM articles WHERE state='pending'") == [(3,)]
    job = Database(board.path).claim_next(NOW)
    assert job["kind"] == "official" and job["publisher"] == fed.NAME
    assert job["published_at"] == stamp("2026-12-22T19:00:00Z")
    assert job["body"] == "The board met.\n\nFirst fact."


def test_unchanged_feed_and_body_revision(board):
    assert board.poll()["new"] == 1
    board.data[A] = page("Revised.")
    assert board.poll(15)["details"] == 0
    assert board.poll(1440)["corrections"] == 1
    assert board.poll(2880)["corrections"] == 0
    archived = list(board.path.parent.rglob("*.json"))
    assert len(archived) == 1
    assert json.loads(archived[0].read_text(encoding="utf-8"))["body"].startswith("Revised.")
    assert board.rows("SELECT body_text FROM articles") == [("The board met.\n\nFirst fact.",)]
    archived[0].write_text("damage")
    before = board.checkpoint()
    assert board.poll(4320)["error"] == "damaged_correction"
    assert board.checkpoint() == before


@pytest.mark.parametrize("field", ["title", "published_at"])
def test_correction_must_be_durable_before_advancing(board, field, monkeypatch):
    board.poll()
    previous = board.checkpoint()
    updated = item(title="Corrected") if field == "title" else item(when="Wed, 23 Dec 2026 19:01:00 GMT")
    board.data[fed.FEED] = feed(updated, item(B))
    with monkeypatch.context() as m:

        def fail(*args):
            raise OSError("full")

        m.setattr(fed.os, "replace", fail)
        assert board.poll(15)["error"] == "storage"
    assert board.checkpoint() == previous
    assert board.rows("SELECT url FROM articles") == [(A,)]
    assert not list(board.path.parent.rglob("*.json"))
    result = board.poll(30)
    assert result["corrections"] == result["new"] == 1
    assert board.poll(45)["new"] == 0
    assert len(list(board.path.parent.rglob("*.json"))) == 1


def test_storage_rollback_and_resume(board, monkeypatch):
    board.data[fed.FEED] = feed(item(), item(B))
    original = Database.save_batch

    def reject_second(self, sid, items, *args, **kwargs):
        items[1]["publisher"] = None  # NOT NULL failure after first insert
        return original(self, sid, items, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Database, "save_batch", reject_second)
        assert board.poll()["error"] == "storage"
    assert board.checkpoint() == (None, None)
    assert not board.rows("SELECT * FROM articles")
    assert board.poll(15)["new"] == 2
    assert board.poll(30)["new"] == 0


@pytest.mark.parametrize(
    "response,code",
    [
        (b"", "empty_response"),
        (b"X" * (fed.LIMIT + 1), "too_large"),
        (b"<rss>", "invalid_xml"),
        (b"<!DOCTYPE rss><rss/>", "invalid_xml"),
        (b"<html/>", "wrong_feed"),
        (feed(item(when="invalid")), "invalid_time"),
        (feed(item(when="Wed, 23 Dec 2026 14:00:00")), "invalid_time"),
        (feed(item(title=" ")), "invalid_item"),
        (feed(item(url=A + "?other")), "invalid_item"),
        (feed(item(url="https://example.org/")), "invalid_item"),
        (feed(item(), item(title="Changed")), "conflicting_items"),
        (httpx.Response(503), "http_503"),
        (httpx.Response(302, headers={"location": "https://example.org/"}), "http_302"),
    ],
)
def test_failed_feed_keeps_position_and_recovers(board, response, code):
    board.poll()
    pos = board.checkpoint()
    board.data[fed.FEED] = response
    assert board.poll(15)["error"] == code
    assert board.checkpoint() == pos
    assert board.poll(29)["status"] == "waiting"
    assert board.urls == [fed.FEED, A, fed.FEED]
    board.data[fed.FEED] = feed(item(), item(B))
    assert board.poll(30)["new"] == 1
    assert board.rows("SELECT last_error FROM sources") == [(None,)]


@pytest.mark.parametrize("wait", ["2400", format_datetime(NOW + timedelta(minutes=40)), "5"])
def test_retry_after_persists_at_detail_fetch(board, wait):
    board.data[fed.FEED] = feed(item(), item(B))
    board.data[B] = httpx.Response(429, headers={"Retry-After": wait})
    delay = 15 if wait == "5" else 40
    assert board.poll()["retry_at"] == stamp(NOW + timedelta(minutes=delay))
    assert not board.rows("SELECT * FROM articles")
    board.data[B] = page()
    assert board.poll(delay - 1)["status"] == "waiting"
    assert board.poll(delay)["new"] == 2


def test_valid_no_news_disabled_and_reopen(board):
    board.poll()
    before = board.checkpoint()
    board.data[fed.FEED] = feed()
    result = board.poll(15)
    assert result["items"] == result["new"] == 0
    assert board.checkpoint()[0] == before[0]
    assert board.checkpoint()[1] != before[1]
    with Database(board.path).transaction(True) as c:
        c.execute("UPDATE sources SET enabled=0")
    assert board.poll(30)["status"] == "disabled"
    assert board.urls == [fed.FEED, A, fed.FEED]


@pytest.mark.parametrize("data", [b"<p>Missing</p>", page()[:106], b"\xff"])
def test_broken_detail_is_not_saved(board, data):
    board.data[A] = data
    assert board.poll()["status"] == "error"
    assert board.checkpoint() == (None, None)
    board.data[A] = page()
    assert board.poll(15)["new"] == 1


def test_future_publication_waits_for_its_time(board):
    board.data[fed.FEED] = feed(item(when=format_datetime(NOW + timedelta(minutes=30))))
    assert board.poll()["new"] == 1
    db = Database(board.path)
    assert db.claim_next(NOW) is None
    assert db.claim_next(NOW + timedelta(minutes=30))["tries"] == 1


def test_retry_after_measured_from_response(board, monkeypatch):
    # Time spent downloading the feed must not shorten a server's wait.
    board.poll()
    clock = iter([NOW + timedelta(minutes=m) for m in (15, 15, 17, 17)])
    real_time = fed.time_of
    monkeypatch.setattr(
        fed, "time_of", lambda value=None: next(clock) if value is None else real_time(value)
    )
    board.data[fed.FEED] = httpx.Response(429, headers={"retry-after": "1800"})
    with httpx.Client(transport=httpx.MockTransport(board.get)) as client:
        assert fed.poll(Database(board.path), client)["retry_at"] == stamp(NOW + timedelta(minutes=47))


def test_failed_flush_leaves_no_partial_correction(board, monkeypatch):
    board.poll()
    before = board.checkpoint()
    board.data[fed.FEED] = feed(item(title="Changed"))

    def failed(fd):
        raise OSError("full")

    monkeypatch.setattr(fed.os, "fsync", failed)
    assert board.poll(15)["error"] == "storage"
    assert board.checkpoint() == before
    assert not list(board.path.parent.glob("*.corrections/*"))


@pytest.mark.parametrize(
    ("error", "code", "second"),
    [
        (httpx.ConnectError("down"), "network", 0.5),
        (httpx.ConnectTimeout("down"), "timeout", 0.5),
        (httpx.ReadTimeout("late"), "timeout", 15),
        (httpx.RemoteProtocolError("cut"), "network", 15),
    ],
)
def test_lost_connection_is_retried_in_the_next_round(board, error, code, second):
    """Nothing reached the site, so ask again soon. A site that keeps breaking off gets its full wait."""
    board.poll()
    before = board.checkpoint()
    board.data[fed.FEED] = error
    first = board.poll(15)
    assert first["error"] == code and first["retry_at"] == stamp(NOW + timedelta(minutes=15.5))
    assert board.poll(15.4)["status"] == "waiting"
    again = board.poll(15.5)
    assert again["retry_at"] == stamp(NOW + timedelta(minutes=15.5 + second))
    assert board.checkpoint() == before
    board.data[fed.FEED] = feed(item(), item(B))
    assert board.poll(15.5 + second)["new"] == 1
