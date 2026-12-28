"""SEC refusal tests use fixed time and no external network or project key."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from email.utils import format_datetime
from pathlib import Path
from threading import Event

import httpx
import pytest
from test_annual_setup import listing
from test_company_filings import Sec, poll
from test_us_feeds import AT

from app import company_filings as current
from app import fed_feed, news_loop, sec_annual, sec_watch
from app.db import Database, stamp
from app.sec_wait import SecClient

CONTACT = "test@example.org"
URL = current.feed_url("NVDA")


@pytest.fixture
def db(tmp_path):
    obj = Database(tmp_path / "news.sqlite3", demo=True)
    with obj.transaction(True) as c:
        for ticker in ("NVDA", "AMD"):
            ko, en, _ = sec_annual.NAMES[ticker]
            c.execute(
                "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES(?,?,?,?)",
                (ticker.lower(), ticker, ko, en),
            )
    return obj


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("3600", 3600),
        (format_datetime(AT + timedelta(hours=2), usegmt=True), 7200),
        (None, 900),
        ("garbage", 900),
        ("5", 900),
        ("-1", 900),
        (format_datetime(AT - timedelta(hours=1), usegmt=True), 900),
        ("9" * 80, 900),
    ],
)
def test_reset_and_expiry(db, header, seconds):
    calls = []

    def respond(req):
        calls.append(req.url)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": header} if header else {})
        return httpx.Response(200, content=b"ok")

    home = db.path.parent / "annual"
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        for elapsed in (0, seconds - 1, seconds):
            now = AT + timedelta(seconds=elapsed)
            gate = SecClient(client, home, clock=lambda now=now: now)
            if elapsed < seconds:
                with pytest.raises(fed_feed.FeedError, match="http_429"):
                    fed_feed.request_bytes(gate, URL, lambda now=now: now)
                assert len(calls) == 1
                assert gate.requests == int(not elapsed)
                assert json.loads(gate.path.read_bytes()) == {
                    "code": "http_429",
                    "until": stamp(AT + timedelta(seconds=seconds)),
                }
            else:
                assert fed_feed.request_bytes(gate, URL, lambda now=now: now) == b"ok"
                assert len(calls) == 2


@pytest.mark.parametrize("code", [403, 429, 503])
@pytest.mark.parametrize("part", ["list", "body", "index", "exhibit"])
def test_current_blocks_setup_even_after_change(db, monkeypatch, code, part):
    sec = Sec()
    body = sec.add(1)
    page = {
        "list": URL,
        "body": body,
        "index": next(k for k in sec.pages if k.endswith("-index.htm")),
        "exhibit": next(k for k in sec.pages if k.endswith("/pr.htm")),
    }[part]
    sec.status[page] = code
    result = poll(db, sec)
    assert result["companies"]["NVDA"]["error"] == f"http_{code}"
    assert sec.seen[-1] == page
    count = len(sec.seen)
    folder = db.path.parent / "annual" / "sec"
    folder.mkdir(exist_ok=True)
    manifest = folder / "manifest.json"
    before = b'{"companies":{}}'
    manifest.write_bytes(before)
    monkeypatch.setattr(sec_annual, "time_of", lambda: AT + timedelta(minutes=14))
    blocked = sec_annual.capture(
        folder, CONTACT, transport=httpx.MockTransport(sec.handle), pause=lambda _: None
    )
    assert blocked["requests"] == 0
    assert manifest.read_bytes() == before
    assert len(sec.seen) == count
    result = poll(Database(db.path, demo=True), sec, AT + timedelta(minutes=14), companies=("amd",))
    assert result["status"] == "waiting" and len(sec.seen) == count
    sec.status.clear()
    assert poll(Database(db.path, demo=True), sec, AT + timedelta(minutes=15))["new"] == 1


@pytest.mark.parametrize("code", [403, 429, 503])
@pytest.mark.parametrize("part", ["list", "body"])
def test_setup_blocks_current(db, monkeypatch, code, part):
    calls = []

    def respond(req):
        calls.append(str(req.url))
        if part == "body" and req.url.host == "data.sec.gov":
            return httpx.Response(200, json=listing())
        return httpx.Response(code, headers={"Retry-After": "3600"})

    monkeypatch.setattr(sec_annual, "time_of", lambda *a: AT if not a else current.time_of(*a))
    folder = db.path.parent / "annual" / "sec"
    result = sec_annual.capture(
        folder, CONTACT, transport=httpx.MockTransport(respond), pause=lambda _: None
    )
    assert result["requests"] == len(calls) == (1 if part == "list" else 2)
    assert result["companies"]["AAPL"]["status"] == f"http_{code}"
    sec = Sec()
    sec.add(2)
    assert poll(db, sec, AT + timedelta(seconds=3599))["status"] == "waiting" and not sec.seen
    assert poll(db, sec, AT + timedelta(hours=1))["new"] == 1


def test_second_process_changes_company(db):
    sec = Sec()
    sec.status[URL] = 429
    poll(db, sec)
    # The new Python process has no shared clients or clocks and opens the DB from disk.
    script = """
import sys, httpx
from app import company_filings as cf
from app.db import Database, time_of
db=Database(sys.argv[1],demo=True)
sent=[]
def send(req):
    sent.append(str(req.url))
    return httpx.Response(404)
with httpx.Client(transport=httpx.MockTransport(send)) as client:
    for when in sys.argv[2:]:
        result=cf.poll(db,("amd",),client,now=time_of(when),pause=lambda _:None)
        print(result["status"],len(sent))
"""
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            script,
            str(db.path),
            stamp(AT + timedelta(seconds=899)),
            stamp(AT + timedelta(seconds=900)),
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        check=True,
        timeout=45,
        text=True,
    )
    assert result.stdout.splitlines() == ["waiting 0", "error 1"]


def test_concurrent_refusal_serialized(tmp_path):
    entered, release, second = Event(), Event(), Event()
    requests = []

    def respond(req):
        requests.append(str(req.url))
        entered.set()
        assert release.wait(10)
        return httpx.Response(503, headers={"Retry-After": "3600"})

    def read(annual):
        with httpx.Client(transport=httpx.MockTransport(respond)) as raw:
            if annual:
                return sec_annual.download(sec_annual.annual_client(raw, tmp_path), URL)
            second.set()
            return fed_feed.request_bytes(SecClient(raw, tmp_path), URL, current.time_of)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(read, True)
        try:
            assert entered.wait(10)
            b = pool.submit(read, False)
            assert second.wait(10)
            assert not b.done()
        finally:
            release.set()
        with pytest.raises(sec_annual.Problem, match="http_503"):
            a.result(timeout=10)
        with pytest.raises(fed_feed.FeedError, match="http_503"):
            b.result(timeout=10)
    assert requests == [URL]


def test_malformed_window_stops_only_that_store(tmp_path):
    sent = []

    def respond(req):
        sent.append(str(req.url))
        return httpx.Response(200, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        gate = SecClient(client, tmp_path)
        for data in (
            b"{",
            b'{"code":"http_403","until":null}',
            b'{"code":"http_429","until":"invalid"}',
        ):
            gate.path.write_bytes(data)
            with pytest.raises(ValueError, match="invalid_sec_wait"):
                fed_feed.request_bytes(gate, URL, current.time_of)
        assert not sent
        assert (
            fed_feed.request_bytes(SecClient(client, tmp_path / "separate"), URL, current.time_of)
            == b"ok"
        )
        assert sent == [URL]


@pytest.mark.parametrize("code", [403, 429, 503])
def test_worker_sync_round_trip(db, monkeypatch, code):
    # 8-K to 10-K at minute 14. At minute 15 a new 10-K refusal must protect 8-K again.
    moment = [AT + timedelta(minutes=14)]
    calls = []

    def respond(req):
        calls.append(str(req.url))
        return httpx.Response(code, headers={"Retry-After": "3600"})

    annual = db.path.parent / "annual" / "sec"
    annual.mkdir(parents=True)
    sec_annual.record(
        annual / "manifest.json", {"companies": {k: {"status": "saved"} for k in current.COMPANIES}}
    )
    original = httpx.Client
    monkeypatch.setattr(news_loop, "LIVE", db.path)
    # This case exercises a scheduled scan of an intact catalog, not missing-file repair.
    monkeypatch.setattr(news_loop, "source_issues", lambda *_: {})
    monkeypatch.setattr(
        news_loop, "scan", lambda *a: sec_watch.scan(*a, pause=lambda _: None, at=moment[0])
    )
    monkeypatch.setattr(sec_annual, "time_of", lambda: moment[0])
    sec = Sec()
    sec.status[URL] = code
    assert poll(db, sec)["status"] == "error"
    with monkeypatch.context() as m:
        m.setattr(
            httpx, "Client", lambda **kw: original(**(kw | {"transport": httpx.MockTransport(respond)}))
        )
        assert news_loop.sync_sec(db, None, CONTACT) == {"AAPL": f"http_{code}"}
        assert not calls
        moment[0] += timedelta(minutes=1)
        assert news_loop.sync_sec(db, None, CONTACT) == {"AAPL": f"http_{code}"}
        assert calls == [current.feed_url("AAPL")]
    sec.status.clear()
    sec.add(1)
    assert poll(db, sec, AT + timedelta(minutes=74))["status"] == "waiting"
    assert sec.seen == [URL]
    assert poll(db, sec, AT + timedelta(minutes=75))["new"] == 1


def test_old_source_marker_survives_company_change(db):
    current.register(db, ("nvda",))
    with db.transaction(True) as c:
        c.execute(
            "UPDATE sources SET last_error=? WHERE feed_url=?",
            ("http_429|" + stamp(AT + timedelta(hours=1)), URL),
        )
    sec = Sec()
    assert poll(db, sec, AT, companies=("amd",))["status"] == "waiting" and not sec.seen


def test_nonrefusal_does_not_stop_another_issuer(db):
    sec = Sec()
    sec.status[URL] = 404
    poll(db, sec)
    poll(db, sec, AT, companies=("amd",))
    assert sec.seen == [URL, current.feed_url("AMD")]
