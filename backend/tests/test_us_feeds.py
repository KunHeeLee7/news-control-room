"""No external requests. Exercise four concurrent paths with deterministic RSS fixtures."""

import json
from datetime import timedelta
from email.utils import format_datetime
from threading import Event

import httpx
import pytest

from app import fed_feed as fed
from app.db import Database, stamp, time_of
from app.us_feeds import FEEDS, KEYS, WITH_FACTS, Collectors, parse_items, supply

AT = time_of("2026-12-25T14:00:00Z")
URLS = {"fed": fed.FEED, **{key: v.url for key, v in FEEDS.items()}}
TITLES = {"fed": "FRB: Press Release - Monetary Policy", **{k: v.channel for k, v in FEEDS.items()}}
LINKS = {
    "facts": "https://www.whitehouse.gov/fact-sheets/2026/12/facts-{}/",
    "fed": "https://www.federalreserve.gov/newsevents/pressreleases/monetary2026122{}a.htm",
    "wh": "https://www.whitehouse.gov/presidential-actions/2026/12/action-{}/",
    "dol": "http://www.dol.gov/newsroom/releases/eta/eta2026122{}",
    "eia": "https://www.eia.gov/todayinenergy/detail.php?id=123{}",
}


def item(key, i, title="News", link=None):
    url = link or LINKS[key].format(i)
    body = """<nav>Skip</nav><p class="wp-block-paragraph">Official <b>text</b>.
    <script>script text</script></p><p>Share</p>"""
    return f"""<item><title>{title}</title><link>{url}</link>
    <pubDate>Tue, 22 Dec 2026 09:00:00 EST</pubDate>
    <description>Official&amp;nbsp;text.</description>
    <content:encoded><![CDATA[{body}]]></content:encoded></item>"""


def rss(key, *items):
    return (
        f'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
        f"<title>{TITLES[key]}</title>{''.join(items)}</channel></rss>"
    ).encode()


class Server:
    def __init__(self):
        self.round = 0
        self.override = {}

    def handle(self, request):
        url = str(request.url)
        if fed.LINK.fullmatch(url):
            return httpx.Response(
                200,
                content=b'<p class="releaseTime">For release</p>'
                b'<div class="col-sm-8"><p>Official text.</p></div>',
            )
        key = next(k for k, v in URLS.items() if v == url)
        if key in self.override:
            return self.override[key]()
        return httpx.Response(200, content=rss(key, *(item(key, i) for i in range(self.round + 1))))


@pytest.fixture
def group(tmp_path):
    db = Database(tmp_path / "isolated.sqlite3")
    server = Server()
    with Collectors(db, transport=httpx.MockTransport(server.handle), pause=lambda _: None) as pool:
        yield db, server, pool
    with db.transaction() as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert not c.execute("SELECT * FROM model_calls").fetchall()


def cycle(server, pool, n):
    server.round = n
    jobs = pool.submit(now=AT + timedelta(minutes=n * 15))
    return {key: job.result(timeout=10) for key, job in jobs.items()}


def state(db, key):
    with db.transaction() as c:
        return tuple(
            c.execute(
                "SELECT cursor_value,last_success_at,last_error FROM sources WHERE feed_url=?",
                (URLS[key],),
            ).fetchone()
        )


def verify(db, count):
    with db.transaction() as c:
        for key in KEYS:
            expected = {LINKS[key].format(i).replace("http:", "https:") for i in range(count)}
            rows = c.execute(
                """SELECT a.url,a.state FROM articles a JOIN sources s ON s.id=a.source_id
                WHERE s.feed_url=?""",
                (URLS[key],),
            ).fetchall()
            assert len(rows) == count
            assert {r[0] for r in rows} == expected
            assert all(r[1] == "pending" for r in rows)
            assert set(json.loads(state(db, key)[0])["recent"]) == expected


def failure(code):
    if code == "timeout":
        raise httpx.ReadTimeout("late")
    if code == "http_429":
        return httpx.Response(429, headers={"Retry-After": "1800"})
    return httpx.Response(200, content=b"<rss>")


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("code", ["timeout", "http_429", "invalid_xml"])
def test_two_healthy_cycles_then_catch_up(group, key, code):
    db, server, pool = group
    assert all(v["new"] == 1 for v in cycle(server, pool, 0).values())
    before = state(db, key)[:2]
    server.override[key] = lambda: failure(code)
    for n in (1, 2):
        results = cycle(server, pool, n)
        assert len(results) == 4
        if n == 2 and code == "http_429":
            assert results[key]["status"] == "waiting"
        else:
            assert results[key]["error"] == code
        assert state(db, key)[:2] == before
        assert state(db, key)[2].startswith(code + "|")
        for k in set(KEYS) - {key}:
            assert results[k]["new"] == 1
            assert state(db, k)[2] is None
    server.override.clear()
    restored = cycle(server, pool, 3)
    assert restored[key]["new"] == 3
    verify(db, 4)
    assert state(db, key)[2] is None
    assert all(v["status"] == "waiting" for v in cycle(server, pool, 3).values())


@pytest.mark.parametrize("key", KEYS)
def test_blocked_request_does_not_hold_other_sources_or_resubmit(group, key):
    db, server, pool = group
    started, release = Event(), Event()

    def block():
        started.set()
        assert release.wait(20)
        raise httpx.ReadTimeout("blocked")

    server.override[key] = block
    active = pool.submit(now=AT)
    try:
        assert started.wait(10)
        for other in set(KEYS) - {key}:
            assert active[other].result(timeout=10)["new"] == 1
        for n in (1, 2):
            healthy = cycle(server, pool, n)
            assert set(healthy) == set(KEYS) - {key}
            assert all(v["new"] == 1 for v in healthy.values())
            assert not active[key].done()
    finally:
        release.set()
    assert active[key].result(timeout=10)["error"] == "timeout"
    server.override.clear()
    assert cycle(server, pool, 3)[key]["new"] == 4
    verify(db, 4)


@pytest.mark.parametrize("key", KEYS)
def test_valid_empty_is_not_failure(group, key):
    db, server, pool = group
    cycle(server, pool, 0)
    old = state(db, key)
    server.override[key] = lambda: httpx.Response(200, content=rss(key))
    assert cycle(server, pool, 1)[key]["items"] == 0
    now = state(db, key)
    assert old[0] == now[0] and old[1] != now[1] and not now[2]
    server.override.clear()
    assert cycle(server, pool, 2)[key]["new"] == 2
    verify(db, 3)


def test_quarantine_conflict_and_empty_id_without_duplicates(group):
    db, server, pool = group
    e = "eia"
    raw = rss(
        e,
        item(e, 1),
        item(e, 1),
        item(e, 2),
        item(e, 2, "Other"),
        item(e, 3, link="https://www.eia.gov/todayinenergy/detail.php?id="),
    )
    server.override[e] = lambda: httpx.Response(200, content=raw)
    result = cycle(server, pool, 0)[e]
    assert (result["received"], result["quarantined"], result["new"]) == (5, 3, 1)
    assert cycle(server, pool, 1)[e]["new"] == 0
    assert len(list(db.path.parent.glob("*.quarantine/*.json"))) == 3
    assert list(json.loads(state(db, e)[0])["recent"]) == [LINKS[e].format(1)]


@pytest.mark.parametrize("key", ["dol", "eia", "wh"])
def test_parse_tz_body_and_cross_domain(key):
    good, bad, total = parse_items(
        key, rss(key, item(key, 1), item(key, 2, link="https://example.org/"))
    )
    assert total == 2 and len(good) == len(bad) == 1
    assert good[0]["published_at"] == "2026-12-22T14:00:00.000000Z"
    assert good[0]["body"] == "Official text."
    assert good[0]["url"].startswith("https://")
    with pytest.raises(fed.FeedError, match="wrong_feed"):
        parse_items(key, rss("fed"))
    with pytest.raises(fed.FeedError, match="invalid_xml"):
        parse_items(key, b"<!DOCTYPE rss>" + rss(key))


@pytest.mark.parametrize("key", ["dol", "eia", "wh"])
def test_rss_revision_within_day_preserves_original(group, key):
    db, server, pool = group
    cycle(server, pool, 0)
    raw = rss(key, item(key, 0, "Corrected"))
    server.override[key] = lambda: httpx.Response(200, content=raw)
    assert cycle(server, pool, 1)[key]["corrections"] == 1
    assert cycle(server, pool, 2)[key]["corrections"] == 0
    assert len(list(db.path.parent.glob("*.corrections/*.json"))) == 1
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM articles WHERE title='Corrected'").fetchone()[0] == 0


def test_local_failure_isolated(group):
    db, server, pool = group

    def broken():
        raise RuntimeError("not for logs")

    server.override["wh"] = broken
    results = cycle(server, pool, 0)
    assert results["wh"] == {"status": "error", "error": "source_exception", "kind": "RuntimeError"}
    assert state(db, "wh")[2].startswith("source_exception|")
    assert all(results[k]["new"] == 1 for k in ("fed", "eia", "dol"))
    server.override.clear()
    assert cycle(server, pool, 1)["wh"]["new"] == 2
    verify(db, 2)


def test_supply_uses_rss_time_not_download(group):
    db, server, pool = group
    cycle(server, pool, 0)
    result = supply(db, AT)
    assert set(result) == set(KEYS)
    for source in result.values():
        assert source["windows"]["1"]["published"] == 0
        assert source["windows"]["7"]["published"] == 1
        assert source["windows"]["30"]["starts_after_window"]


def test_fact_sheets_are_separate_and_include_bullets():
    fragment = item("facts", 0).replace(
        "</p><p>Share",
        '</p><ul class="wp-block-list"><li>One<ul><li>Nested</li></ul></li><li>Two</li></ul><p>Share',
    )
    rows, rejects, count = parse_items(
        "facts", rss("facts", fragment, fragment, item("facts", 1, link=LINKS["wh"].format(1)))
    )
    assert len(rows) == len(rejects) == 1 and count == 3
    assert rows[0]["body"] == "Official text.\n\nOne\n\nNested\n\nTwo"
    assert rejects[0]["reason"] == "invalid_link"
    with pytest.raises(fed.FeedError, match="wrong_feed"):
        parse_items("wh", rss("facts", fragment))


@pytest.mark.parametrize("code", ["http_429", "invalid_xml"])
def test_facts_opt_in_outage_and_recovery(tmp_path, code):
    db = Database(tmp_path / "extra.sqlite3")
    server = Server()
    server.override["facts"] = lambda: failure(code)
    with Collectors(
        db, transport=httpx.MockTransport(server.handle), pause=lambda _: None, include_facts=True
    ) as pool:
        first = cycle(server, pool, 0)
        assert first["facts"]["error"] == code
        assert all(first[k]["new"] == 1 for k in KEYS)
        server.override.clear()
        assert cycle(server, pool, 1)["facts"]["status"] == "waiting"
        assert cycle(server, pool, 4)["facts"]["new"] == 5
        server.round = 4
        jobs = pool.submit(now=AT + timedelta(minutes=120))
        assert all(job.result(timeout=10)["new"] == 0 for job in jobs.values())
    verify(db, 5)
    assert supply(db, AT)["facts"]["stored"] == 5


def dated(key, i, days, title="News"):
    return item(key, i, title).replace(
        "Tue, 22 Dec 2026 09:00:00 EST", format_datetime(AT + timedelta(days=days))
    )


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
@pytest.mark.parametrize("rolled", [False, True])
def test_every_source_catches_up_after_a_long_outage(tmp_path, error, rolled):
    """Over an hour without a connection. New, late and corrected releases are each kept once."""
    db = Database(tmp_path / "outage.sqlite3")
    lists = {key: [dated(key, 1, -3), dated(key, 2, -1)] for key in WITH_FACTS}
    server = Server()
    down = []

    def handle(request):
        if down:
            down.append(str(request.url))
            raise error("away", request=request)
        key = next((k for k, url in URLS.items() if url == str(request.url)), None)
        return httpx.Response(200, content=rss(key, *lists[key])) if key else server.handle(request)

    def cursors():
        with db.transaction() as c:
            return [json.loads(r[0]) for r in c.execute("SELECT cursor_value FROM sources")]

    with Collectors(
        db, transport=httpx.MockTransport(handle), pause=lambda _: None, include_facts=True
    ) as pool:

        def poll(minute):
            jobs = pool.submit(now=AT + timedelta(minutes=minute))
            return {key: job.result(timeout=10) for key, job in jobs.items()}

        assert all(r["new"] == 2 for r in poll(0).values())
        before = cursors()
        down.append("cut")
        for minute in range(60, 130):
            assert {r["status"] for r in poll(minute).values()} == {"error"}
        assert len(down) == 1 + 70 * 5 and cursors() == before
        down.clear()
        for key in lists:
            fresh = [dated(key, 3, -0.5), dated(key, 4, -0.1)]
            late = [dated(key, 1, -3), dated(key, 2, -1, "Corrected"), dated(key, 5, -2)]
            lists[key] = fresh if rolled else late + fresh
        # The next round already reads every source, also the one that is normally read once an hour.
        back = poll(130)
        assert {(r["new"], r["corrections"]) for r in back.values()} == {(2, 0) if rolled else (3, 1)}
        assert {(r["new"], r["corrections"]) for r in poll(191).values()} == {(0, 0)}
    with db.transaction() as c:
        stored = c.execute("SELECT count(*), count(DISTINCT url) FROM articles").fetchone()
        assert tuple(stored) == ((20, 20) if rolled else (25, 25))
        assert c.execute("SELECT count(*) FROM sources WHERE last_error IS NOT NULL").fetchone()[0] == 0
    # A list that no longer reaches the last release seen leaves a hole. It must be told, not hidden.
    hole = [stamp(AT + timedelta(days=-1)), stamp(AT + timedelta(days=-0.5))]
    assert [c.get("gap") for c in cursors()] == [hole if rolled else None] * 5


def test_empty_release_does_not_hide_the_others():
    empty = item("eia", 2).replace("Official&amp;nbsp;text.", "")
    good, bad, total = parse_items("eia", rss("eia", item("eia", 1), empty))
    assert len(good) == 1 and total == 2
    assert [row["reason"] for row in bad] == ["missing_content"]
