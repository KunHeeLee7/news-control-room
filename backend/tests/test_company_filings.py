"""Form 8-K intake with a mock SEC. No network, key or filing index."""

import json
from datetime import timedelta

import httpx
import pytest
import test_pipeline
from test_news_loop import metered
from test_pipeline import CARD, LABEL, Stub, rows
from test_us_feeds import AT

from app import company_filings as filings
from app import news_loop as loop
from app.classify import COMPANY_LABEL
from app.db import stamp
from app.fed_feed import FeedError

db = test_pipeline.db
CIK = filings.COMPANIES["NVDA"]
BASE = f"https://www.sec.gov/Archives/edgar/data/{CIK}/"
MAIN = """<html><head><title>junk</title></head><body>
<div style="display: none"><div>hidden</div>metadata</div><ix:header>more metadata</ix:header>
<p>Cover page</p><p>Item 2.02. Results</p><p>3</p><p>Signatures</p>
<p>Item 2.02. Results of Operations</p><p>NVIDIA Corporation issued a press release.</p>
<p>This information shall not be deemed &ldquo;filed&rdquo; for any purpose.</p>
<p>Item 9.01 Exhibits</p><p>99.1 list</p><p>SIGNATURE</p><p>Signer</p></body></html>"""
RELEASE = "<TYPE>EX-99.1<html><body><p>Revenue rose 103%<br>Data center grew</p></body></html>"


def number(n):
    return f"0001045810-26-{n:06d}"


def index_page(*kinds):
    cells = "".join(
        f'<tr><td>1</td><td>x</td><td><a href="#">{name}</a> &nbsp;iXBRL</td><td>{kind}</td></tr>'
        for kind, name in kinds
    )
    return f"<table>{cells}</table>"


class Sec:
    def __init__(self):
        self.rows = []
        self.pages = {}
        self.seen = []
        self.agents = set()
        self.status = {}

    def add(self, n, *, items="2.02,9.01", form="8-K", when=AT, main=MAIN, exhibit=RELEASE):
        self.rows.append((form, number(n), stamp(when), items, f"r{n}.htm"))
        folder = BASE + number(n).replace("-", "") + "/"
        self.pages[f"{folder}r{n}.htm"] = main
        kinds = [(form, f"r{n}.htm")] + ([("EX-99.1", "pr.htm")] if exhibit else [])
        self.pages[f"{folder}{number(n)}-index.htm"] = index_page(*kinds)
        self.pages[f"{folder}pr.htm"] = exhibit
        return f"{folder}r{n}.htm"

    def submissions(self):
        names = ("form", "accessionNumber", "acceptanceDateTime", "items", "primaryDocument")
        columns = dict(zip(names, map(list, zip(*self.rows, strict=True)), strict=True))
        return json.dumps({"cik": str(CIK), "tickers": ["NVDA"], "filings": {"recent": columns}})

    def handle(self, request):
        url = str(request.url)
        self.seen.append(url)
        self.agents.add(request.headers["user-agent"])
        if url in self.status:
            return httpx.Response(self.status[url])
        if url == filings.feed_url("NVDA"):
            return httpx.Response(200, content=self.submissions())
        return httpx.Response(200, content=self.pages[url]) if url in self.pages else httpx.Response(404)


@pytest.fixture
def sec(db):
    with db.transaction(True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES('nvda','NVDA','엔비디아','NVIDIA')"
        )
    return Sec()


def poll(db, sec, at=AT, contact=None, companies=("nvda",)):
    with loop.Collectors(
        db,
        transport=httpx.MockTransport(sec.handle),
        pause=lambda _: None,
        companies=companies,
        contact=contact,
    ) as feeds:
        feeds.keys = tuple(k for k in feeds.keys if k == "sec")
        return {k: f.result() for k, f in feeds.submit(now=at).items()}.get("sec")


def test_new_report_once_with_release_text(db, sec):
    url = sec.add(1)
    assert poll(db, sec)["new"] == 1
    saved = rows(db, "SELECT url,title,publisher,body_text,published_at,source_kind FROM articles")
    assert saved == [
        (
            url,
            "NVIDIA 8-K: Results of Operations and Financial Condition",
            "NVIDIA · SEC 8-K",
            (
                "Item 2.02. Results of Operations\nNVIDIA Corporation issued a press release.\n"
                "Revenue rose 103%\nData center grew"
            ),
            stamp(AT),
            "official",
        )
    ]
    count = len(sec.seen)
    assert poll(db, sec, AT + timedelta(minutes=14))["status"] == "waiting" and len(sec.seen) == count
    again = poll(db, sec, AT + timedelta(minutes=16))
    assert (again["status"], again["new"], len(sec.seen)) == ("ok", 0, count + 1)


def test_only_recent_current_reports(db, sec):
    sec.add(1, form="10-Q")
    sec.add(2, when=AT - timedelta(days=31))
    sec.add(3, when=AT + timedelta(seconds=1))
    sec.add(4, form="8-K/A", exhibit=None)
    assert poll(db, sec)["new"] == 1
    assert rows(db, "SELECT title FROM articles") == [
        ("NVIDIA 8-K/A: Results of Operations and Financial Condition",)
    ]


def test_bad_filing_is_set_aside_without_blocking(db, sec):
    sec.add(1, main="<html><p>No item here</p></html>", when=AT - timedelta(hours=1))
    sec.add(2)
    result = poll(db, sec)["companies"]["NVDA"]
    assert (result["new"], result["quarantined"]) == (1, 1)
    files = list(db.path.with_name(db.path.name + ".quarantine").iterdir())
    assert [json.loads(f.read_text(encoding="utf-8"))["reason"] for f in files] == ["missing_items"]
    count = len(sec.seen)
    poll(db, sec, AT + timedelta(minutes=16))
    assert len(sec.seen) == count + 1  # neither filing is downloaded again


def test_outage_keeps_position_and_retries(db, sec):
    url = sec.add(1)
    sec.status[url] = 503
    assert poll(db, sec)["companies"]["NVDA"]["error"] == "http_503"
    assert not rows(db, "SELECT id FROM articles")
    sec.status.clear()
    assert poll(db, sec, AT + timedelta(minutes=5))["status"] == "waiting"
    assert poll(db, sec, AT + timedelta(minutes=16))["new"] == 1


def test_oversized_exhibit_keeps_the_statement(db, sec, monkeypatch):
    sec.add(1, exhibit="<html><p>" + "x" * 5000 + "</p></html>")
    monkeypatch.setattr(filings.fed, "LIMIT", 3000)
    assert poll(db, sec)["new"] == 1
    assert rows(db, "SELECT body_text FROM articles")[0][0].endswith("issued a press release.")


def test_refusal_stops_the_other_companies(db, sec):
    with db.transaction(True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES('tsla','TSLA','테슬라','Tesla')"
        )
    sec.status[filings.feed_url("NVDA")] = 403
    result = poll(db, sec, companies=("nvda", "tsla"))
    assert result["status"] == "error" and list(result["companies"]) == ["NVDA"]


def test_only_selected_and_known_companies(db, sec):
    sec.add(1)
    # The fixture's synthetic company has no SEC number.
    assert poll(db, sec, companies=("chip",)) == {"status": "waiting", "new": 0, "companies": {}}
    assert poll(db, sec, companies=()) is None
    assert not sec.seen


def test_contact_goes_only_into_the_header(db, sec):
    sec.add(1)
    poll(db, sec)
    assert not any("@" in agent for agent in sec.agents)
    poll(db, sec, AT + timedelta(minutes=16), contact="team@example.org")
    assert any(agent.endswith("team@example.org") for agent in sec.agents)
    assert not any("example.org" in url for url in sec.seen)


@pytest.mark.parametrize(
    "change",
    [
        lambda doc: doc | {"cik": "1"},
        lambda doc: doc | {"tickers": ["AMD"]},
        lambda doc: {"cik": doc["cik"], "tickers": doc["tickers"]},
        lambda doc: [],
    ],
)
def test_rejects_other_or_damaged_submissions(sec, change):
    sec.add(1)
    with pytest.raises(FeedError):
        filings.reports("NVDA", json.dumps(change(json.loads(sec.submissions()))), AT)


def test_lead_leaves_room_for_the_release():
    long = "<html><p>Item 1.01 Agreement</p>" + "<p>" + "term " * 100 + "</p>"
    main = (long + "<p>" + "clause " * 100 + "</p>" * 1) + "<p>" + "more " * 400 + "</p></html>"
    text = filings.compose(main.encode(), ["1.01"], RELEASE.encode())
    assert text.endswith("Revenue rose 103%\nData center grew")
    assert len(text) <= filings.LEAD + 100
    alone = filings.compose(page("Item 8.01 " + "word " * 5000), ["8.01"])
    assert filings.LIMIT - 10 < len(alone) <= filings.LIMIT


def test_report_becomes_a_card_under_the_company(db, sec):
    sec.add(1)
    stub = Stub()
    stub.replies = [LABEL, CARD | {"key_value": "103%"}]
    meter = metered(db, stub)
    with loop.Collectors(
        db, transport=httpx.MockTransport(sec.handle), pause=lambda _: None, companies=("nvda",)
    ) as feeds:
        feeds.keys = ("sec",)
        result = loop.cycle(db, feeds, meter, None, ("nvda",), jobs=1, now=AT)
    assert result["sources"]["sec"]["new"] == 1 and result["events"] == 1
    assert stub.requests[0]["messages"][0]["content"] == COMPANY_LABEL
    assert "엔비디아(으)로 쓴다" in stub.requests[1]["messages"][0]["content"]
    assert rows(db, "SELECT country,institution FROM events") == [("US", "issuer:nvda")]


def test_first_poll_keeps_the_company_scope(db, sec):
    """Sources exist before any download, so a slow first poll cannot lose the company."""
    with loop.Collectors(db, companies=("nvda",)):
        assert rows(db, "SELECT feed_url,kind FROM sources WHERE feed_url LIKE '%sec.gov%'") == [
            (filings.feed_url("NVDA"), "official")
        ]
    assert not sec.seen


def test_refusal_pauses_every_company_for_the_requested_time(db, sec):
    with db.transaction(True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES('tsla','TSLA','테슬라','Tesla')"
        )

    def deny(request):
        sec.seen.append(str(request.url))
        return httpx.Response(429, headers={"retry-after": "3600"})

    sec.handle = deny
    both = ("nvda", "tsla")
    poll(db, sec, companies=both)
    for minute in (1, 16, 59):
        assert poll(db, sec, AT + timedelta(minutes=minute), companies=both)["status"] == "waiting"
    assert len(sec.seen) == 1
    poll(db, sec, AT + timedelta(minutes=61), companies=both)
    assert len(sec.seen) == 2


@pytest.mark.parametrize("status", [404, 500, 301])
def test_late_page_is_retried_and_does_not_hide_others(db, sec, status):
    url = sec.add(1, when=AT - timedelta(hours=1))
    sec.add(2)
    sec.status[url] = status
    first = poll(db, sec)["companies"]["NVDA"]
    assert (first["new"], first["failing"], first["quarantined"]) == (1, 1, 0)
    del sec.status[url]
    assert poll(db, sec, AT + timedelta(minutes=16))["new"] == 1


def test_missing_page_is_set_aside_after_a_day(db, sec):
    url = sec.add(1)
    sec.status[url] = 404
    poll(db, sec)
    last = poll(db, sec, AT + timedelta(hours=25))["companies"]["NVDA"]
    assert (last["failing"], last["quarantined"]) == (0, 1)


def test_missing_release_falls_back_to_the_statement(db, sec):
    release = sec.add(1).replace("r1.htm", "pr.htm")
    sec.status[release] = 404
    assert poll(db, sec)["new"] == 0
    assert poll(db, sec, AT + timedelta(hours=25))["new"] == 1
    assert "Revenue" not in rows(db, "SELECT body_text FROM articles")[0][0]


def test_interrupted_poll_keeps_finished_downloads(db, sec):
    sec.add(1, when=AT - timedelta(hours=1))
    sec.status[sec.add(2)] = 503
    assert poll(db, sec)["status"] == "error"
    assert len(rows(db, "SELECT id FROM articles")) == 1


def test_bad_name_affects_one_filing_and_exhibit_only_is_ignored(db, sec):
    sec.add(1)
    sec.add(2, items="9.01")
    sec.rows.append(("8-K", number(3), stamp(AT), "8.01", "report.pdf"))
    result = poll(db, sec)["companies"]["NVDA"]
    assert (result["items"], result["new"], result["quarantined"]) == (2, 1, 1)


def page(*paragraphs):
    return ("<html>" + "".join(f"<p>{p}</p>" for p in paragraphs) + "</html>").encode()


def test_every_item_survives_beside_a_release():
    main = page(
        "Item 2.02 Results.",
        "Results were released.",
        "Item 5.02 Officers.",
        "The chief financial officer resigned. " + "Further detail follows here. " * 100,
        "Item 8.01 Other.",
        "A buyback was approved.",
    )
    text = filings.compose(main, ["2.02", "5.02", "8.01"], RELEASE.encode())
    for part in ("Results were", "officer resigned.", "buyback was approved.", "Revenue rose 103%"):
        assert part in text
    assert len(text) < 2000


@pytest.mark.parametrize(
    ("paragraphs", "items"),
    [
        (
            [
                (
                    "Item 7.01 Disclosure. The Company will cut jobs. "
                    "The information in this Item shall not be deemed “filed” for any purpose."
                )
            ],
            ["7.01"],
        ),
        (
            [
                "<span>Item 8.01</span><span>Other Events.</span>",
                "The Company will cut jobs.",
                "Item 8.01 of this report shall not be deemed filed.",
            ],
            ["8.01"],
        ),
        (["Items 2.02 and 7.01. Results", "The Company will cut jobs."], ["2.02", "7.01"]),
    ],
)
def test_unusual_layouts_keep_the_news(paragraphs, items):
    text = filings.compose(page(*paragraphs), items)
    assert text.count("will cut jobs.") == 1 and "deemed" not in text


def test_unreadable_release_keeps_the_statement():
    assert filings.compose(page("Item 8.01 Merger agreed."), ["8.01"], b"<p>no document</p>") == (
        "Item 8.01 Merger agreed."
    )


def test_company_name_is_not_a_sentence_end():
    first = "On May 1, 2026, Meta Platforms, Inc. (the “Company”) agreed to buy a U.S. Robotics unit."
    main = page(
        "Item 1.01 Agreement.", first + " The price is confidential. " + "Long terms follow " * 120
    )
    text = filings.compose(main, ["1.01"], RELEASE.encode())
    assert f"{first} The price is confidential.\nRevenue" in text


def test_real_clock_and_adjacent_refusal(db, sec):
    """The service passes no time, unlike the other tests."""
    sec.status[filings.feed_url("NVDA")] = 403
    assert poll(db, sec, at=None)["status"] == "error"
    assert poll(db, sec, at=None)["status"] == "waiting" and len(sec.seen) == 1
