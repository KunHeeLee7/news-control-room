"""SEC filing identity and recovery. All URLs are intercepted by MockTransport."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import httpx
import pytest
import test_filing_input
from test_company_filings import MAIN, Sec, index_page, number, poll
from test_pipeline import rows
from test_us_feeds import AT

from app import company_filings as cf
from app.db import Database, stamp
from app.sec_annual import url_for

db = test_filing_input.db
URL = cf.feed_url("NVDA")


def rename(sec, name, index=0):
    sec.rows[index] = (*sec.rows[index][:-1], name)


def move(sec, name, index=0):
    rename(sec, name, index)
    form, accession, *_ = sec.rows[index]
    url = url_for("NVDA", accession, name)
    sec.pages[url] = MAIN
    sec.pages[url.rsplit("/", 1)[0] + "/" + accession + "-index.htm"] = index_page((form, name))
    return url


def cursor(db):
    return json.loads(rows(db, "SELECT cursor_value FROM sources WHERE name LIKE '%SEC 8-K%'")[0][0])


def again(db, sec, minutes):
    return poll(Database(db.path, demo=True), sec, AT + timedelta(minutes=minutes))["companies"]["NVDA"]


@pytest.mark.parametrize("form", ["8-K", "8-K/A"])
def test_changed_name_preserves_article_after_restart_and_cursor_loss(db, form):
    sec = Sec()
    url = sec.add(1, form=form)
    assert poll(db, sec)["new"] == 1
    before = rows(db, "SELECT * FROM articles")
    with db.transaction(True) as c:
        c.execute("UPDATE sources SET cursor_value=NULL")
    for i, name in enumerate(("second.htm", "third.html", "r1.htm"), 1):
        move(sec, name)
        sec.seen.clear()
        assert again(db, sec, 16 * i)["new"] == 0
        assert sec.seen == [URL]
        assert rows(db, "SELECT * FROM articles") == before
    assert rows(db, "SELECT url FROM articles") == [(url,)]


def test_existing_duplicates_untouched_and_amendment_saved(db):
    sec = Sec()
    sec.add(1)
    current = move(sec, "fresh.htm")
    amended = sec.add(2, form="8-K/A")
    cf.register(db, ("nvda",))
    sid = rows(db, "SELECT id FROM sources")[0][0]
    items = [
        {
            "url": url_for("NVDA", number(1), name),
            "title": "existing",
            "published_at": stamp(AT),
            "publisher": "NVDA",
        }
        for name in ("old.htm", "old2.htm")
    ]
    db.save_batch(sid, items, now=AT - timedelta(days=1))
    before = rows(db, "SELECT * FROM articles ORDER BY id")
    assert poll(db, sec)["new"] == 1 and current not in sec.seen
    assert rows(db, "SELECT * FROM articles ORDER BY id LIMIT 2") == before
    assert rows(db, "SELECT url FROM articles ORDER BY id DESC LIMIT 1") == [(amended,)]


def test_same_number_across_issuers_does_not_collide(db):
    sec = Sec()
    url = sec.add(1, exhibit=None)
    other = url_for("AMD", number(1), "r1.htm")

    def handle(req):
        if str(req.url) == cf.feed_url("AMD"):
            doc = json.loads(sec.submissions())
            return httpx.Response(200, json=doc | {"cik": cf.COMPANIES["AMD"], "tickers": ["AMD"]})
        if str(req.url) == other:
            return httpx.Response(200, content=MAIN.replace("NVIDIA Corporation", "AMD"))
        if str(req.url) == other.rsplit("/", 1)[0] + "/" + number(1) + "-index.htm":
            return httpx.Response(200, content=index_page(("8-K", "r1.htm")))
        return sec.handle(req)

    assert poll(db, sec)["new"] == 1
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert cf.poll(db, ("amd",), client, now=AT, pause=lambda _: None)["new"] == 1
    assert rows(db, "SELECT url FROM articles ORDER BY id") == [(url,), (other,)]


@pytest.mark.parametrize(
    "bad", ["../bad.htm", "bad/path.htm", "a.pdf", "https://other.test/f.htm", "", None, {}]
)
def test_bad_path_normalizes_and_is_saved_once(db, bad):
    sec = Sec()
    url = sec.add(1)
    rename(sec, bad)
    for minute in (0, 16):
        state = again(db, sec, minute)
        assert (state["new"], state["quarantined"]) == (0, 1)
    assert sec.seen == [URL, URL]
    rename(sec, "r1.htm")
    assert again(db, sec, 32)["new"] == 1
    assert again(db, sec, 48)["new"] == 0
    assert sec.seen.count(url) == 1 and rows(db, "SELECT url FROM articles") == [(url,)]
    assert not any(cursor(db).values())


@pytest.mark.parametrize("reason", ["invalid_path", "http_404", "missing_items"])
def test_legacy_quarantine_can_recover_without_migration(db, reason):
    sec = Sec()
    sec.add(1)
    cf.register(db, ("nvda",))
    legacy = {"skipped": {number(1): reason}, "failing": {}}
    with db.transaction(True) as c:
        c.execute("UPDATE sources SET cursor_value=?", (json.dumps(legacy),))
    assert again(db, sec, 0)["new"] == 1
    assert again(db, sec, 16)["new"] == 0
    assert not any(cursor(db).values())


def test_content_quarantine_only_reopens_on_changed_url(db):
    sec = Sec()
    url = sec.add(1, main="<html><p>No filing here.</p></html>")
    assert again(db, sec, 0)["quarantined"] == 1
    assert again(db, sec, 2 * 1440)["quarantined"] == 1
    assert sec.seen.count(url) == 1
    fixed = move(sec, "new-name.htm")
    assert again(db, sec, 2 * 1440 + 16)["new"] == 1
    assert rows(db, "SELECT url FROM articles") == [(fixed,)]
    assert not any(cursor(db).values())


def test_changed_valid_path_gets_its_own_retry_window(db):
    sec = Sec()
    old = sec.add(1)
    sec.status[old] = 404
    assert again(db, sec, 0)["failing"] == 1
    second = move(sec, "v2.htm")
    sec.status[second] = 404
    result = again(db, sec, 1500)
    assert (result["failing"], result["quarantined"]) == (1, 0)
    assert cursor(db)["failing"][number(1)] == stamp(AT + timedelta(minutes=1500))
    assert again(db, sec, 3000)["quarantined"] == 1
    third = move(sec, "v3.htm")
    assert again(db, sec, 3016)["new"] == 1
    assert rows(db, "SELECT url FROM articles") == [(third,)]


def test_404_recovers_at_original_address_without_hammering(db):
    sec = Sec()
    url = sec.add(1)
    sec.status[url] = 404
    assert again(db, sec, 0)["failing"] == 1
    assert again(db, sec, 1440)["quarantined"] == 1
    assert again(db, sec, 1456)["quarantined"] == 1
    assert sec.seen.count(url) == 2
    assert again(db, sec, 2880)["quarantined"] == 1
    assert sec.seen.count(url) == 3
    sec.status.clear()
    assert again(db, sec, 4305)["new"] == 0 and sec.seen.count(url) == 3
    assert again(db, sec, 4320)["new"] == 1
    assert again(db, sec, 4336)["new"] == 0 and sec.seen.count(url) == 4
    assert not any(cursor(db).values())


def test_refusal_mid_recovery_and_cursor_pruning(db):
    sec = Sec()
    sec.add(1)
    rename(sec, "bad.htm/path")
    assert again(db, sec, 0)["quarantined"] == 1
    fixed = move(sec, "fixed.htm")
    sec.status[fixed] = 429
    assert poll(db, sec, AT + timedelta(minutes=16))["status"] == "error"
    sec.status.clear()
    assert poll(db, sec, AT + timedelta(minutes=30))["status"] == "waiting"
    assert again(db, sec, 31)["new"] == 1
    assert again(db, sec, 47)["new"] == 0
    assert sec.seen.count(fixed) == 2
    assert not any(cursor(db).values())


def test_simultaneous_workers_cannot_save_two_names(db):
    first, second = Sec(), Sec()
    original = first.add(1)
    second.add(1)
    move(second, "other.htm")
    other = Database(db.path, demo=True)
    entered, release = Event(), Event()

    def pause(_):
        entered.set()
        assert release.wait(15)

    def worker():
        with httpx.Client(transport=httpx.MockTransport(first.handle)) as client:
            return cf.poll(db, ("nvda",), client, now=AT, pause=pause)

    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(worker)
        try:
            assert entered.wait(15)
            assert poll(other, second)["status"] == "waiting"
            assert not second.seen
        finally:
            release.set()
        assert job.result(timeout=15)["new"] == 1
    assert again(other, second, 16)["new"] == 0 and second.seen == [URL]
    assert rows(db, "SELECT url FROM articles") == [(original,)]
