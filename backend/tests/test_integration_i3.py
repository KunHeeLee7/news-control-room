"""I3 joins the launcher, real SQLite cursors, shared SEC hold and issuer collector offline."""

import json
import time
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
import test_filing_input
from test_company_filings import Sec, poll
from test_filing_input import set_time
from test_launch import cycle
from test_news_loop import NoFeeds, metered, wall_clock
from test_pipeline import Stub
from test_us_feeds import AT

from app import company_filings as cf
from app import news_loop, sec_annual
from app import service_status as status
from app.db import stamp, time_of

db = test_filing_input.db
URL = cf.feed_url("NVDA")
MAIL = "test@example.org"


@pytest.fixture
def watch(db, monkeypatch):
    now = wall_clock(monkeypatch, AT)
    worker = SimpleNamespace(began=stamp(), started=time.monotonic(), alive=lambda: True, why="offline")
    monkeypatch.setattr(status, "LIVE", db.path)
    monkeypatch.setattr(status, "server_part", lambda _: ("정상", "offline"))
    monkeypatch.setattr(news_loop, "LIVE", db.path)

    def view(minutes=0, companies=("nvda",), *, annual=True, scope="service", **kw):
        now["wall"] = AT + timedelta(minutes=minutes)
        check = dict.fromkeys(cf.COMPANIES, "ok") if annual else {"AAPL": "ConnectError"}
        last = cycle(maintenance={"index": "ready", "sec": check}, **kw)
        sec_annual.record(
            db.path.parent / "worker.json",
            {"start": stamp(), "scope": scope, "companies": companies, "cycles": [last]},
        )
        return status.look(db, worker, 10, "")

    return view


@pytest.mark.parametrize("code", [403, 429, 503])
def test_single_refusal_expires_before_green(db, watch, code):
    sec = Sec()
    sec.add(1)
    sec.status[URL] = code
    assert poll(db, sec)["status"] == "error"
    parts = watch()
    assert parts["공시"][0] == "정상" and "10-K" in parts["공시"][1]
    assert parts[status.CURRENT][0] == "대기" and str(code) in parts[status.CURRENT][1]
    assert watch(14, ("amd",))[status.CURRENT][0] == "대기"
    assert watch(15)[status.CURRENT][0] == "확인 못 함"
    assert sec.seen == [URL]
    sec.status.clear()
    assert poll(db, sec, time_of())["new"] == 1
    assert watch(15)[status.CURRENT][0] == "정상"
    parts = watch(16, annual=False)
    assert parts["공시"][0] == "확인 못 함" and parts[status.CURRENT][0] == "정상"


def test_partial_and_late_completion(db, watch):
    sec = Sec()
    sec.add(1)
    both = ("amd", "nvda")
    assert poll(db, sec, companies=both)["new"] == 1  # AMD 404, NVDA 200
    state, msg = watch(companies=both)[status.CURRENT]
    assert state == "부분" and "AMD" in msg and "1/2" in msg
    assert watch(scope="trial").get(status.CURRENT) is None
    assert watch(sources={"sec": {"status": "collecting"}})[status.CURRENT][0] == "정상"
    assert watch(31)[status.CURRENT][0] != "정상"


def test_mixed_quarantine_and_later_fix(db, watch):
    sec = Sec()
    sec.add(1)
    sec.add(2)
    set_time(sec, None)
    assert poll(db, sec)["new"] == 1
    assert "격리" in watch()[status.CURRENT][1]
    set_time(sec, stamp(AT))
    assert poll(db, sec, AT + timedelta(minutes=15))["new"] == 1
    assert watch(15)[status.CURRENT][0] == "정상"


def test_shared_record_overrides_cached_success(db, watch):
    sec = Sec()
    sec.add(1)
    assert poll(db, sec)["new"] == 1
    path = db.path.parent / "annual/sec-wait.json"
    until = stamp(AT + timedelta(minutes=15))
    sec_annual.record(path, {"code": "http_429", "until": until})
    assert watch()[status.CURRENT][0] == "대기"
    assert "대기 후" in watch(15)[status.CURRENT][1]
    assert poll(db, sec, time_of())["new"] == 0
    assert watch(15)[status.CURRENT][0] == "정상"
    path.write_text("{}", encoding="utf-8")
    assert watch(15)[status.CURRENT][0] == "미확인"


def test_missing_catalog_while_blocked(db, watch, monkeypatch):
    sec = Sec()
    sec.status[URL] = 429
    assert poll(db, sec)["status"] == "error"
    home = db.path.parent / "annual/sec"
    monkeypatch.setattr(httpx.Client, "stream", lambda *a, **kw: pytest.fail("request during pause"))
    expected = dict.fromkeys(cf.COMPANIES, "not_requested") | {"AAPL": "http_429"}
    assert news_loop.sync_sec(db, None, MAIL) == expected
    assert not (home / "manifest.json").exists()
    assert not (home / "progress.json").exists()


@pytest.mark.parametrize("trial", [False, True])
def test_worker_wiring_and_no_contact_in_report(db, watch, monkeypatch, trial):
    entered = []

    def factory(database, **options):
        assert database is db
        entered.append(options)
        return nullcontext(NoFeeds())

    monkeypatch.setattr(news_loop, "available_index", lambda _: nullcontext(None))
    monkeypatch.setattr(news_loop, "sync_sec", lambda *_: {})
    output = db.path.parent / "worker.json"
    report = news_loop.run(
        db,
        metered(db, Stub(), cap=1),
        ("nvda",),
        rounds=1,
        jobs=1,
        interval=60,
        output=output,
        contact=MAIL,
        trial=trial,
        feeds_factory=factory,
    )
    assert entered == [{"include_facts": True, "companies": () if trial else ("nvda",), "contact": MAIL}]
    assert (
        not report["requests"]
        and MAIL not in json.dumps(report)
        and MAIL not in output.read_text("utf8")
    )


def test_late_single_recovery_keeps_other_companies(db, watch):
    sec = Sec()
    sec.add(1)
    assert poll(db, sec)["new"] == 1
    both = ("nvda", "amd")
    failure = {"status": "error", "companies": {"AMD": {"status": "error"}}}
    kw = {"start": stamp(AT + timedelta(minutes=1)), "sources": {"sec": failure}}
    assert watch(1, both, **kw)[status.CURRENT][0] == "부분"
    # A successful AMD submission list with no recent 8-K is still a completed check.
    data = json.loads(sec.submissions())
    data.update(cik=str(cf.COMPANIES["AMD"]), tickers=["AMD"])
    data["filings"]["recent"]["form"] = ["10-K"]
    sec.pages[cf.feed_url("AMD")] = json.dumps(data)
    assert poll(db, sec, AT + timedelta(minutes=2), companies=both)["status"] == "ok"
    assert watch(2, both, **kw)[status.CURRENT][0] == "정상"
    kw["sources"] = {"sec": {"status": "error", "error": "source_exception"}}
    assert watch(2, both, **kw)[status.CURRENT][0] != "정상"


def test_worker_stopped_cannot_claim_fresh_results(db, watch, monkeypatch):
    sec = Sec()
    sec.add(1)
    assert poll(db, sec)["new"] == 1
    monkeypatch.setattr(status, "worker_part", lambda *_: ("멈춤", "offline"))
    parts = watch()
    assert parts["공시"][0] == parts[status.CURRENT][0] == "미확인"
