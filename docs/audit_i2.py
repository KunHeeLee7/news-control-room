"""I2 offline acceptance probes. Copy into the audited backend/tests and run explicitly.

Only temporary SQLite databases and mocked SEC, feed and model transports are used.
The additional checks deliberately fail when an acceptance condition is violated.
"""

import json
from contextlib import nullcontext
from datetime import timedelta

import httpx
import pytest
from test_company_filings import MAIN, Sec, index_page, poll
from test_news_loop import metered
from test_pipeline import CARD, LABEL, Stub, rows
from test_us_feeds import AT, Server

# isort: split
from app import company_filings as cf
from app import news_loop, sec_annual, sec_watch
from app.db import Database, stamp
from app.fed_feed import FeedError
from app.us_feeds import WITH_FACTS, Collectors

IDS = tuple(t.lower() for t in cf.COMPANIES)
CONTACT = "audit@example.org"


@pytest.fixture
def db(tmp_path):
    store = Database(tmp_path / "news.sqlite3", demo=True)
    with store.transaction(True) as conn:
        for ticker in cf.COMPANIES:
            ko, en, _ = sec_annual.NAMES[ticker]
            conn.execute(
                "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES(?,?,?,?)",
                (ticker.lower(), ticker, ko, en),
            )
    yield store
    assert rows(store, "PRAGMA integrity_check") == [("ok",)]
    assert not rows(store, "PRAGMA foreign_key_check")


def test_ten_issuers_through_worker(db):
    responses = {}
    for key, cik in cf.COMPANIES.items():
        _, name, _ = sec_annual.NAMES[key]
        number = f"{cik:010d}-26-000001"
        url = sec_annual.url_for(key, number, "release.htm")
        doc = {
            "cik": str(cik),
            "tickers": [key],
            "filings": {
                "recent": {
                    "form": ["8-K"],
                    "items": ["2.02"],
                    "primaryDocument": ["release.htm"],
                    "acceptanceDateTime": [stamp(AT)],
                    "accessionNumber": [number],
                    "reportDate": ["2026-12-24"],
                }
            },
        }
        assert sec_watch.annual_rows(key, doc, AT) == []
        responses[cf.feed_url(key)] = json.dumps(doc)
        responses[url] = MAIN.replace("NVIDIA Corporation", name)
        responses[url.rsplit("/", 1)[0] + "/" + number + "-index.htm"] = index_page(
            ("8-K", "release.htm")
        )

    def respond(request):
        return httpx.Response(200, content=responses[str(request.url)])

    stub = Stub()
    stub.replies = [LABEL, CARD] * 10
    with Collectors(
        db, transport=httpx.MockTransport(respond), pause=lambda _: None, companies=IDS
    ) as pool:
        pool.keys = ("sec",)
        actual = news_loop.cycle(db, pool, metered(db, stub), None, IDS, jobs=10, now=AT)
    assert actual["sources"]["sec"]["new"] == 10
    saved = rows(
        db,
        """SELECT s.feed_url,a.url,e.institution FROM articles a
                       JOIN sources s ON a.source_id=s.id JOIN events e ON e.id=a.event_id""",
    )
    assert len(saved) == 10 and {i for _, _, i in saved} == {"issuer:" + i for i in IDS}
    for url, article, issuer in saved:
        key = issuer.split(":")[1].upper()
        assert url == cf.feed_url(key)
        assert f"/data/{cf.COMPANIES[key]}/" in article
    assert rows(db, "SELECT state,relation,count(*) FROM event_companies GROUP BY state,relation") == [
        ("pending", None, 100)
    ]
    assert rows(
        db,
        "SELECT count(*) FROM (SELECT event_id FROM event_companies GROUP BY event_id HAVING count(DISTINCT company_id)=10)",
    ) == [(10,)]
    assert len(stub.requests) == 20
    assert rows(db, "SELECT count(*) FROM company_documents") == [(0,)]
    assert rows(db, "SELECT count(*) FROM event_companies") == [(100,)]


def test_range_form_and_amendment(db):
    sec = Sec()
    first = sec.add(1, when=AT - timedelta(days=30) + timedelta(seconds=1))
    sec.add(2, when=AT - timedelta(days=30))
    sec.add(3, when=AT + timedelta(hours=1))
    sec.add(4, form="10-K")
    sec.add(5, form="10-K/A")
    corrected = sec.add(6, form="8-K/A")
    sec.add(7, items="9.01")
    sec.rows.append(sec.rows[0])
    assert poll(db, sec)["new"] == 2
    assert rows(db, "SELECT url FROM articles ORDER BY id") == [(first,), (corrected,)]
    assert "8-K/A" in rows(db, "SELECT title FROM articles ORDER BY id")[1][0]
    assert poll(Database(db.path, demo=True), sec, AT + timedelta(minutes=16))["new"] == 0


def test_accession_survives_filename_change(db):
    sec = Sec()
    original = sec.add(1, exhibit=None)
    assert poll(db, sec)["new"] == 1
    sec.rows[0] = (*sec.rows[0][:-1], "updated.htm")
    sec.pages[original.replace("r1.htm", "updated.htm")] = MAIN
    index = next(k for k in sec.pages if k.endswith("-index.htm"))
    sec.pages[index] = index_page(("8-K", "updated.htm"))
    second = poll(Database(db.path, demo=True), sec, AT + timedelta(minutes=16))
    assert second["new"] == 0, rows(db, "SELECT url FROM articles ORDER BY id")


def test_corrected_path_rechecked(db):
    sec = Sec()
    sec.add(1)
    valid = sec.rows[0]
    sec.rows[0] = (*valid[:-1], "bad/path.htm")
    assert poll(db, sec)["companies"]["NVDA"]["quarantined"] == 1
    sec.rows[0] = valid
    result = poll(db, sec, AT + timedelta(minutes=16))
    assert result["new"] == 1, result


def test_broken_acceptance_does_not_hide_good_neighbor(db):
    sec = Sec()
    sec.add(1)
    sec.add(2)
    bad = list(sec.rows[0])
    bad[2] = "not-a-date"
    sec.rows[0] = tuple(bad)
    result = poll(db, sec)
    assert result["new"] == 1, result


@pytest.mark.parametrize(
    "change", ["wrong_cik", "wrong_ticker", "unequal_columns", "conflicting_number", "ticker_string"]
)
def test_identity_and_format(change):
    sec = Sec()
    sec.add(1)
    if change == "conflicting_number":
        sec.rows.append((*sec.rows[0][:-1], "different.htm"))
    data = json.loads(sec.submissions())
    if change == "wrong_cik":
        data["cik"] = cf.COMPANIES["AMD"]
    if change == "wrong_ticker":
        data["tickers"] = ["MSFT"]
    if change == "unequal_columns":
        data["filings"]["recent"]["items"] = []
    if change == "ticker_string":
        data["tickers"] = "NOTNVDA"
    with pytest.raises(FeedError):
        cf.reports("NVDA", json.dumps(data), AT)


@pytest.mark.parametrize("code", [403, 429, 503])
def test_pause_restart_and_other_feeds(db, code):
    other = Server()
    requests = []

    def respond(request):
        if request.url.host == "data.sec.gov":
            requests.append(str(request.url))
            assert request.headers["user-agent"].endswith(CONTACT)
            return httpx.Response(code, headers={"Retry-After": "3600"})
        assert CONTACT not in request.headers["user-agent"]
        return other.handle(request)

    for minutes, count in [(0, 1), (16, 1), (59, 1), (60, 2)]:
        store = Database(db.path, demo=True)
        with Collectors(
            store,
            transport=httpx.MockTransport(respond),
            pause=lambda _: None,
            include_facts=True,
            companies=IDS,
            contact=CONTACT,
        ) as pool:
            jobs = pool.submit(now=AT + timedelta(minutes=minutes))
            results = {k: f.result() for k, f in jobs.items()}
        if minutes == 0:
            assert all(results[k]["status"] == "ok" and results[k]["new"] == 1 for k in WITH_FACTS), (
                results
            )
        assert len(requests) == count
    assert rows(db, "SELECT count(*) FROM articles") == [(5,)]


@pytest.mark.parametrize("code", [403, 429, 503])
def test_annual_refusal_also_pauses_current(db, monkeypatch, code):
    folder = db.path.parent / "annual" / "sec"
    folder.mkdir(parents=True)
    path = folder / "manifest.json"
    path.write_text(json.dumps({"companies": {k: {"status": "saved"} for k in cf.COMPANIES}}))
    other = Server()
    requests = []

    def respond(request):
        if request.url.host == "data.sec.gov":
            requests.append(str(request.url))
            return httpx.Response(code, headers={"Retry-After": "3600"})
        return other.handle(request)

    original = httpx.Client
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(httpx, "Client", lambda **kw: original(**(kw | {"transport": transport})))
    monkeypatch.setattr(news_loop, "LIVE", db.path)
    monkeypatch.setattr(news_loop, "available_index", lambda _: nullcontext(None))
    monkeypatch.setattr(news_loop, "scan", lambda *args: sec_watch.scan(*args, pause=lambda _: None))
    report = news_loop.run(
        db,
        metered(db, Stub(), cap=1),
        IDS,
        rounds=1,
        jobs=1,
        interval=60,
        output=db.path.parent / "worker.json",
        contact=CONTACT,
        feeds_factory=lambda *a, **kw: Collectors(*a, **kw, pause=lambda _: None),
    )
    cycle = report["cycles"][0]
    assert f"http_{code}" in cycle["maintenance"]["sec"].values()
    assert len(requests) == 1, requests


def test_changed_watchlist_preserves_pause(db):
    requests = []

    def respond(request):
        requests.append(str(request.url))
        return httpx.Response(429, headers={"Retry-After": "3600"})

    for ticker, offset in [("nvda", 0), ("amd", 16)]:
        store = Database(db.path, demo=True)
        with Collectors(
            store,
            transport=httpx.MockTransport(respond),
            pause=lambda _: None,
            companies=(ticker,),
            contact=CONTACT,
        ) as pool:
            pool.keys = ("sec",)
            pool.submit(now=AT + timedelta(minutes=offset))["sec"].result()
    assert requests == [cf.feed_url("NVDA")]


def test_no_timestamp_must_not_become_now(db, monkeypatch):
    from app import db as db_module

    class Frozen(db_module.datetime):
        @classmethod
        def now(cls, tz=None):
            return AT

    monkeypatch.setattr(db_module, "datetime", Frozen)
    sec = Sec()
    sec.add(1)
    form, num, _, items, name = sec.rows[0]
    sec.rows[0] = (form, num, None, items, name)
    outcome = poll(db, sec)
    assert outcome["new"] == 0, rows(db, "SELECT published_at FROM articles")
