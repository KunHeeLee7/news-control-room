"""Input boundaries for SEC current reports. No network, live DB or model."""

import json
from datetime import timedelta

import httpx
import pytest
from test_company_filings import CIK, Sec, number, poll
from test_pipeline import rows
from test_us_feeds import AT

from app import company_filings as cf
from app.db import Database, stamp, time_of
from app.fed_feed import FeedError


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "news.sqlite3", demo=True)
    with db.transaction(True) as c:
        for ticker in ("NVDA", "AMD"):
            c.execute(
                "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES(?,?,?,?)",
                (ticker.lower(), ticker, ticker, ticker),
            )
    yield db
    assert rows(db, "PRAGMA integrity_check") == [("ok",)]
    assert not rows(db, "PRAGMA foreign_key_check")


def data():
    sec = Sec()
    sec.add(1)
    return json.loads(sec.submissions())


def set_time(sec, value, i=0):
    form, accession, _, items, name = sec.rows[i]
    sec.rows[i] = (form, accession, value, items, name)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        " ",
        False,
        0,
        1735000000,
        [],
        {},
        "2026-12-25",
        "2026-12-25T14:00:00",
        "2026-12-25T14:00:00+00:60",
        "2026-12-25T14:00:00+24:00",
        "2026-12-25T14:00:00.0000001Z",
        "2026-12-25#14:00:00Z",
        "2026-12-25T14:00:00Z ",
        "2026-12-25T24:00:00Z",
        "2026-12-25T12:60:00Z",
        "2026-12-25T12:00:60Z",
        "2026-11-31T10:00:00Z",
        "2026-02-29T12:00:00Z",
        "2026-13-02T00:00:00Z",
        "0001-01-01T00:00:00+09:00",
        "9999-12-31T23:59:59-02:00",
    ],
)
def test_invalid_time_is_local_to_one_row(value):
    sec = Sec()
    sec.add(1, form="8-K/A")
    sec.add(2)
    set_time(sec, value)
    rejected = []
    result = cf.reports("NVDA", sec.submissions(), AT, rejected=rejected)
    assert rejected == [{"form": "8-K/A", "number": number(1)}]
    assert [r["number"] for r in result] == [number(2)]


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        ("2026-12-25T23:00:00+09:00", stamp(AT)),
        ("2026-12-25T09:00:00.000-05:00", stamp(AT)),
        ("2026-12-25T23:00:00.000001+09:00", None),
        ("2026-11-25T09:00:00-05:00", None),
        ("2026-11-25T09:00:00.000001-05:00", "2026-11-25T14:00:00.000001Z"),
        ("2026-12-26T00:15:00+11:00", "2026-12-25T13:15:00.000000Z"),
    ],
)
def test_window_after_utc_conversion(when, expected):
    sec = Sec()
    sec.add(1)
    set_time(sec, when)
    rejected = []
    result = cf.reports("NVDA", sec.submissions(), AT, rejected=rejected)
    assert not rejected
    assert [r["accepted"] for r in result] == ([expected] if expected else [])


def test_real_leap_day():
    sec = Sec()
    sec.add(1)
    set_time(sec, "2024-02-29T23:59:59.123Z")
    result = cf.reports("NVDA", sec.submissions(), time_of("2024-03-01T00:00:00Z"))
    assert result[0]["accepted"] == "2024-02-29T23:59:59.123000Z"


def test_undated_row_is_not_a_permanent_skip(db):
    sec = Sec()
    first = sec.add(1, when=AT - timedelta(seconds=2))
    middle = sec.add(2, form="8-K/A")
    last = sec.add(3)
    set_time(sec, None, 1)
    for elapsed, added in [(0, 2), (16, 0)]:
        result = poll(db, sec, AT + timedelta(minutes=elapsed))["companies"]["NVDA"]
        assert (result["new"], result["items"], result["quarantined"]) == (added, 3, 1)
        assert not any(number(2).replace("-", "") in url for url in sec.seen)
        assert rows(db, "SELECT url FROM articles ORDER BY id") == [(first,), (last,)]
    quarantined = list(db.path.with_name(db.path.name + ".quarantine").glob("*.json"))
    assert len(quarantined) == 1
    assert json.loads(quarantined[0].read_bytes()) == {
        "ticker": "NVDA",
        "form": "8-K/A",
        "number": number(2),
        "reason": "invalid_acceptance",
    }
    set_time(sec, "2026-12-25T08:59:59.001-05:00", 1)
    restored = Database(db.path, demo=True)
    assert poll(restored, sec, AT + timedelta(minutes=32))["new"] == 1
    assert rows(restored, "SELECT url,published_at FROM articles ORDER BY id DESC LIMIT 1") == [
        (middle, "2026-12-25T13:59:59.001000Z")
    ]
    assert poll(restored, sec, AT + timedelta(minutes=48))["new"] == 0


def test_no_valid_date_reports_failure_and_retries(db):
    sec = Sec()
    sec.add(1)
    set_time(sec, "2026-12-00T11:00:00Z")
    result = poll(db, sec)
    assert result["status"] == "error" and result["companies"]["NVDA"]["error"] == "invalid_acceptance"
    assert sec.seen == [cf.feed_url("NVDA")]
    assert not rows(db, "SELECT id FROM articles")
    set_time(sec, stamp(AT))
    assert poll(db, sec, AT + timedelta(minutes=15))["new"] == 1


@pytest.mark.parametrize("ticker", cf.COMPANIES)
def test_registered_issuers_accept_integer_or_decimal_cik(ticker):
    doc = data()
    cik = cf.COMPANIES[ticker]
    doc["tickers"] = ["GOOG", "GOOGL"] if ticker == "GOOGL" else [ticker]
    for raw in (cik, str(cik), f"{cik:010d}"):
        doc["cik"] = raw
        report = cf.reports(ticker, json.dumps(doc), AT)
        assert len(report) == 1 and f"/data/{cik}/" in report[0]["url"]


@pytest.mark.parametrize(
    "cik",
    [
        None,
        False,
        [],
        {},
        float(CIK),
        CIK + 0.5,
        cf.COMPANIES["AMD"],
        "1_045810",
        "+1045810",
        " 1045810",
        "1045810 ",
        "00001045810",
        "１０４５８１０",
    ],
)
def test_rejects_ambiguous_cik(cik):
    doc = data() | {"cik": cik}
    with pytest.raises(FeedError, match="wrong_company"):
        cf.reports("NVDA", json.dumps(doc), AT)


@pytest.mark.parametrize(
    "symbols",
    [
        "NVDA",
        "NOTNVDA",
        {"NVDA": 1},
        None,
        [],
        ["NVDA", None],
        ["NVDA", ""],
        ["NVDA "],
        ["nvda"],
        ["NOTNVDA"],
        ["AMD"],
        ["NVDA", ["AMD"]],
    ],
)
def test_exact_ticker_in_list_only(symbols):
    with pytest.raises(FeedError, match="wrong_company"):
        cf.reports("NVDA", json.dumps(data() | {"tickers": symbols}), AT)


@pytest.mark.parametrize("mode", ["missing", "short", "string", "object", "extra"])
def test_ambiguous_column_is_a_batch_error(mode):
    doc = data()
    table = doc["filings"]["recent"]
    key = "acceptanceDateTime"
    if mode == "missing":
        del table[key]
    else:
        table[key] = {"short": [], "string": "x", "object": {"x": 1}, "extra": [None, stamp(AT)]}[mode]
    with pytest.raises(FeedError, match="invalid_submissions"):
        cf.reports("NVDA", json.dumps(doc), AT)


def test_issuer_error_does_not_block_another_company(db):
    sec = Sec()
    url = sec.add(1)
    other = cf.feed_url("AMD")

    def handle(req):
        if str(req.url) == other:
            return httpx.Response(200, json=data())
        return sec.handle(req)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        report = cf.poll(db, ("amd", "nvda"), client, now=AT, pause=lambda _: None)
    assert report["companies"]["AMD"]["error"] == "wrong_company"
    assert report["companies"]["NVDA"]["new"] == 1
    assert rows(db, "SELECT a.url,s.feed_url FROM articles a JOIN sources s ON a.source_id=s.id") == [
        (url, cf.feed_url("NVDA"))
    ]
