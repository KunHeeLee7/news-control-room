import hashlib
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.company_filings import feed_url
from app.db import stamp
from app.rss_events import EventIndex, Filing, canonical, evidence, load_filings, mark
from app.rss_tick import Story
from app.sec_annual import url_for

AT = datetime(2026, 12, 28, 15, tzinfo=UTC)
H = timedelta(hours=1)
BASE = Story("1", AT, "paper.com", "Apple approves $5 billion buyback", "https://paper.com/story")
ACC = "0000320193-26-000123"
FILING = Filing("AAPL", ACC, AT - H, AT - H / 2, False, ("buyback",))


@pytest.mark.parametrize(
    "key", ["utm_source", "utm_medium", "UTM_Campaign", "mod", ".tsrc", "fbclid", "gclid"]
)
def test_only_remove_tracking_keys(key):
    assert canonical("https://www.paper.com/a/?" + key + "=1&g=2#top") == "https://paper.com/a?g=2"
    assert canonical("https://paper.com/a?g=1") != canonical("https://paper.com/a?g=2")
    assert canonical("https://paper.com/a?ref=1") != "https://paper.com/a"


@pytest.mark.parametrize(
    "edits,result",
    [
        ({"url": BASE.url + "?utm_source=x", "id": "2"}, "same_url"),
        ({"url": "https://paper.com/b"}, "same_id"),
        ({"title": "Apple approves $6 billion buyback"}, "revision"),
        ({"id": "2", "url": "https://paper.com/b", "title": BASE.title.upper() + "."}, "same_title"),
        (
            {"id": "2", "url": "https://paper.com/b", "title": "AAPL plans a $5 billion buyback"},
            "possible_duplicate",
        ),
        (
            {"id": "2", "url": "https://paper.com/b", "title": "AAPL updates buyback to $6 billion"},
            "possible_followup",
        ),
        (
            {"id": "2", "url": "https://paper.com/b", "title": "Apple expands buyback"},
            "same_topic_review",
        ),
        (
            {"id": "2", "url": "https://paper.com/b", "title": "Tesla updates buyback to $6 billion"},
            "new",
        ),
        ({"id": "2", "url": "https://paper.com/b", "title": "Apple announces a new dividend"}, "new"),
        ({"id": "2", "url": "https://paper.com/b", "published": AT + 25 * H}, "new"),
        (
            {"id": "2", "url": "https://paper.com/b", "title": "Apple approves $5.2 billion buyback"},
            "possible_followup",
        ),
    ],
)
def test_compare_and_rebuild(edits, result):
    idx = EventIndex()
    assert idx.observe(mark(BASE)) == "new"
    another = mark(replace(BASE, **edits))
    assert idx.observe(another) == result
    assert EventIndex([mark(BASE)]).observe(another) == result
    assert "Apple" not in str(another) and "https" not in str(another)


@pytest.mark.parametrize(
    "change,result",
    [
        ({}, "prior_candidate"),
        ({"ticker": "NVDA"}, "none"),
        ({"subjects": ("earnings",)}, "none"),
        ({"accepted": AT - 49 * H}, "none"),
        ({"collected": AT + H / 2}, "late_collection"),
        ({"accepted": AT + H / 2, "collected": AT + H}, "later_filing"),
        ({"accepted": AT + H / 2, "collected": AT + 2 * H}, "none"),
        ({"amendment": True}, "review"),
    ],
)
def test_no_backdating(change, result):
    row = replace(FILING, **change)
    assert evidence(BASE, [row], AT + H) == result
    if row.collected > AT:
        assert evidence(BASE, [row], AT) == "none"
    assert evidence(BASE, [FILING], AT - H) == "none"


def test_ambiguous_or_ineligible_never_promoted():
    assert evidence(BASE, [FILING, replace(FILING, accession="other")], AT) == "review"
    for title in [
        "Apple and Microsoft approve buyback",
        "Could Apple approve a buyback?",
        "Advertising",
    ]:
        assert evidence(replace(BASE, title=title), [FILING], AT) == "none"


def test_read_existing_format_by_cik_and_submission_not_filename(tmp_path):
    path = tmp_path / "공시 #1.db"
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE sources(id,kind,feed_url);
     CREATE TABLE articles(id INTEGER PRIMARY KEY,source_id,source_kind,url,title,publisher,published_at,collected_at);""")
    db.execute("INSERT INTO sources VALUES (1,'official',?)", (feed_url("AAPL"),))

    initial, now = stamp(AT - H), stamp(AT)

    def insert(url, key="official", published=initial, seen=now):
        db.execute(
            "INSERT INTO articles VALUES(NULL,1,?,?,?, ?, ?,?)",
            (
                key,
                url,
                "Apple 8-K: Results of Operations and Financial Condition; Other Events",
                "Apple · SEC 8-K",
                published,
                seen,
            ),
        )

    insert(url_for("AAPL", ACC, "a.htm"))
    insert(url_for("AAPL", ACC, "b.htm"))
    insert(url_for("MSFT", ACC, "bad.htm"))
    new = url_for("AAPL", ACC[:-1] + "4", "c.htm")
    insert(new, "news")
    insert(new, published="bad")
    insert(new, seen=stamp(AT + H))
    insert(new, published=None)
    insert(new.replace("www.sec.gov", "www.sec.gov.evil"))
    db.commit()
    db.close()
    before = hashlib.sha256(path.read_bytes()).digest()
    assert not load_filings(path, AT - H / 2)
    filings = load_filings(path, AT)
    assert len(filings) == 1 and filings[0].accession == ACC
    assert len(load_filings(path, AT + H)) == 2
    assert (
        evidence(replace(BASE, title="Apple reports quarterly earnings results"), filings, AT)
        == "prior_candidate"
    )
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_overlapping_id_and_url_do_not_mask_a_change():
    idx = EventIndex([mark(BASE)])
    assert idx.observe(mark(replace(BASE, id="2"))) == "same_url"
    other = replace(BASE, id="3", url="https://paper.com/b", title="Tesla announces a dividend")
    assert idx.observe(mark(other)) == "new"
    assert idx.observe(mark(replace(BASE, id="2", url=other.url))) == "revision"


def test_missing_database_never_created(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_filings(tmp_path / "missing.db", AT)
    assert not list(tmp_path.iterdir())
