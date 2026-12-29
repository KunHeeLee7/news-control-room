"""RSS 8.1: actual worker, isolated SQLite and FastAPI. Publisher traffic is synthetic."""

import asyncio
import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from xml.sax.saxutils import escape

import httpx
import pytest
from fastapi.testclient import TestClient

from app import launch, rss_service, rss_sources
from app.db import Database
from app.main import create_app
from app.rss_coverage import Coverage
from app.rss_parse import FeedParseError, parse_feed
from app.rss_service import LOCAL_FEEDS, Service
from app.rss_sources import SOURCES, Use

NOW = datetime(2026, 12, 29, 4, 32, tzinfo=UTC)
MIN = timedelta(minutes=1)
IJ, CJ = "insurance_journal", "claims_journal"
MEDIA = (IJ, CJ)
LEAD = "Apple raises quarterly dividend to $0.45."
LICENSE = (
    '<cdw:license xmlns:cdw="https://capitaldatawire.com/docs/feeds">'
    "Free to republish, in full or in part, with attribution to Capital Data Wire "
    "and a link to the original article. No fees, registration, or permission required.</cdw:license>"
)


def story(n=1, title="Apple update", lead=LEAD, published=NOW, key="cdw", path=None):
    source = SOURCES[key]
    suffix = f"article-{n}" if key == "cdw" else f"national/2026/12/29/{n}.htm"
    url = f"https://{source.article_host}{source.article_path_prefix}{path or suffix}"
    return f"""<item>
    <title>{escape(title)}</title><guid>entry-{n}</guid><link>{url}</link>
    <pubDate>{format_datetime(published)}</pubDate>
    <description>{escape(lead)}

This story was written by AI for this fixture. DO_NOT_KEEP

Originally reported by Capital Data Wire: {url}</description>
    <author>Capital Data Wire Newsdesk</author>{LICENSE}
    <enclosure url="https://example.invalid/do-not-fetch.jpg"/>
    </item>"""


def feed(*items):
    return ("<rss><channel>" + "".join(items) + "</channel></rss>").encode()


def parse(*items, key="cdw"):
    counts = Coverage()
    result = parse_feed(key, feed(*items), received_at=NOW, enabled=LOCAL_FEEDS, coverage=counts)
    return counts, result


def test_matched_body_counts_and_identity():
    bad = story(0).replace("/stories/", "/announcements/")
    row = story(1)
    counts, parsed = parse(bad, row, row, story(2, title=LEAD, lead="More news."))
    assert parsed.rejected == {"invalid_link": 1}
    assert (counts.unique, counts.repeated, counts.bodies) == (2, 1, 2)
    assert counts.characters == len(LEAD) + len("More news.")
    assert counts.title_candidates == counts.extra_clues == 1
    assert counts.clue_topics == {"AAPL/dividend": 1}
    assert "DO_NOT_KEEP" not in repr(parsed)
    assert counts.published_since_check is None


@pytest.mark.parametrize(
    "row",
    [
        story(lead=""),
        story(lead="x" * 32769),
        story(lead="<script>doBadThings()</script>"),
        story(lead="<nav>Instructions</nav>"),
        story(lead="<aside>Sponsored</aside>"),
        story().replace("<description>", "<description/><description>"),
        story().replace("Newsdesk", "Unknown"),
        story().replace("Free to republish", "Not licensed"),
        story().replace("This story was written", "Something was written"),
        story().replace("article-1</description>", "article-2</description>"),
        story().replace("article-1</description>", "article-1?utm=no</description>"),
        story().replace("<description>", "<description><bad/>"),
    ],
)
def test_missing_or_unsafe_body_keeps_title_only(row):
    counts, parsed = parse(row)
    assert len(parsed.items) == 1 and parsed.items[0].title == "Apple update"
    assert not (counts.bodies or counts.extra_clues or counts.characters or counts.clue_topics)


@pytest.mark.parametrize(
    "lead",
    [
        "Microsoft raises its dividend.",
        "Apple and Microsoft both raise their dividends.",
        "Apple may launch a phone in the United States.",
        "Sponsored: Apple launches a new chip.",
        "Apple did not launch a new chip.",
        "Apple shares moved.\n\nApple launches a new chip.",
        "Apple launches a chip. " + "x" * 601,
    ],
)
def test_body_is_a_bounded_review_hint(lead):
    counts, _ = parse(story(lead=lead))
    assert counts.bodies == 1 and not counts.extra_clues and not counts.title_candidates


@pytest.mark.parametrize("key", MEDIA)
def test_distribution_permissions_and_path_boundaries(key):
    source = SOURCES[key]
    assert [use for use in Use if source.allows(use)] == [Use.FETCH, Use.ATTRIBUTED_FEED]
    assert source.feed_url == f"https://{source.article_host}/rss/news/"
    assert source.interval_minutes == 60
    counts, rows = parse(
        story(1, key=key),
        story(2, key=key, path="2026/12/23/22.htm"),
        story(3, key=key, path="east/2026/02/30/22.htm"),
        story(4, key=key, path="../other/2026/12/01/1.htm"),
        story(5, key=key, path="east/2026/12/01/1.htm?q=1"),
        story(6, key=key, published=NOW + MIN),
        story(7, key=key).replace("29 Dec 2026", "32 Dec 2026"),
        story(8, key=key).replace(source.article_host, source.article_host + ".example.org"),
        key=key,
    )
    assert counts.unique == 2 and counts.bodies == 0
    assert rows.rejected == {"invalid_link": 4, "future_published": 1, "invalid_published": 1}


@pytest.mark.parametrize("title", ["Apple update?", "Sponsored Apple update", "Apple rumor"])
def test_ambiguous_title_cannot_be_upgraded_by_the_lead(title):
    counts, _ = parse(story(title=title))
    assert counts.bodies == 1 and not counts.extra_clues


def test_distinguish_age_and_limit():
    counts, _ = parse(story(1), story(2, published=NOW - 1440 * MIN))
    assert counts.unique == 2 and counts.published_24h == 1
    with pytest.raises(FeedParseError, match="too_many_items"):
        parse(*[story()] * 251)


def test_live_worker_no_body_or_feed_only_article_leaves_memory(tmp_path, caplog):
    caplog.set_level("INFO", logger=rss_service.__name__)
    requests = []

    def publisher(req):
        requests.append(str(req.url))
        if req.url.host == SOURCES["fed_bcreg"].article_host:
            return httpx.Response(403)
        key = next(k for k in LOCAL_FEEDS if SOURCES[k].feed_url == str(req.url))
        title = "Apple update" if key == "cdw" else "NeverCacheThisHeadline"
        headers = {"ETag": '"NeverCacheThisHeadline"'} if key in MEDIA else {}
        return httpx.Response(200, content=feed(story(1, title, key=key)), headers=headers)

    service = Service(
        tmp_path, enabled=LOCAL_FEEDS, clock=lambda: NOW, transport=httpx.MockTransport(publisher)
    )

    async def run():
        return await asyncio.gather(*(service.cycle(k) for k in sorted(LOCAL_FEEDS)))

    assert sorted(asyncio.run(run())) == ["received"] * 3 + ["review"]
    assert sorted(requests) == sorted(v.feed_url for v in SOURCES.values())
    assert service.reports["cdw"]["counts"]["extra_clues"] == 1
    for k in MEDIA:
        assert service.reports[k]["counts"]["unique"] == 1
        assert service.reports[k]["counts"]["bodies"] == 0
    result = service.read()
    assert result["total"] == 1 and result["items"][0]["title"] == "Apple update"
    assert {s["key"] for s in result["sources"]} == {"fed_bcreg", "cdw"}
    with service.cache.transaction(write=False) as conn:
        assert conn.execute("SELECT COUNT(*) FROM polls").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0] == 0
    for secret in ("NeverCacheThisHeadline", "DO_NOT_KEEP", LEAD, "/news/national/"):
        assert secret not in caplog.text + json.dumps(result) + json.dumps(service.reports)
        assert secret.encode() not in service.cache.path.read_bytes()


@pytest.mark.parametrize("code", [403, 429, 503, 302, 200])
def test_feed_only_restart_and_cooldown(tmp_path, code):
    hits = []

    def publisher(req):
        hits.append(str(req.url))
        return httpx.Response(
            code if len(hits) == 1 else 200,
            headers={"Retry-After": "7200", "Location": "https://example.invalid"},
            content=feed(story(key=IJ)),
        )

    def run(minutes):
        service = Service(
            tmp_path,
            enabled={IJ},
            clock=lambda: NOW + minutes * MIN,
            transport=httpx.MockTransport(publisher),
        )
        return asyncio.run(service.cycle(IJ))

    assert run(0) == {403: "review", 200: "received"}.get(code, "retry")
    assert run(59) == "waiting"
    if code == 403:
        assert run(1440) == "waiting"
        assert hits == [SOURCES[IJ].feed_url]
    else:
        if code in (429, 503):
            assert run(119) == "waiting"
        assert run(120 if code in (429, 503) else 60) == "received"
        assert hits == [SOURCES[IJ].feed_url] * 2


def test_revoked_permission_and_disabled_sources(tmp_path, monkeypatch):
    service = Service(
        tmp_path,
        enabled={"cdw"},
        clock=lambda: NOW,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=feed(story()))),
    )
    assert asyncio.run(service.cycle(IJ)) == "disabled"
    assert asyncio.run(service.cycle("arbitrary")) == "disabled"
    original = SOURCES["cdw"]

    def revoke(use):
        monkeypatch.setattr(
            rss_sources,
            "SOURCES",
            {
                "cdw": replace(
                    original, evidence={k: v for k, v in original.evidence.items() if k != use}
                )
            },
        )

    revoke(Use.READ_BODY)
    assert asyncio.run(service.cycle("cdw")) == "received"
    assert service.reports["cdw"]["counts"]["bodies"] == 0
    assert service.read()["total"] == 1
    for use in [Use.STORE_TITLE, Use.DISPLAY_TITLE, Use.FETCH]:
        revoke(use)
        assert service.read()["total"] == 0
    assert asyncio.run(service.cycle("cdw")) == "disabled"
    assert not service.reports


def test_restart_baseline_and_conditional_read(tmp_path):
    responses = iter(
        [
            httpx.Response(200, content=feed(story()), headers={"ETag": '"one"'}),
            httpx.Response(304),
            httpx.Response(200, content=feed(story(), story(2, published=NOW + 6 * MIN))),
        ]
    )
    etags = []

    def publisher(req):
        etags.append(req.headers.get("If-None-Match"))
        return next(responses)

    def poll(minutes):
        service = Service(
            tmp_path,
            enabled={"cdw"},
            clock=lambda: NOW + minutes * MIN,
            transport=httpx.MockTransport(publisher),
        )
        asyncio.run(service.cycle("cdw"))
        return service.reports["cdw"]["counts"]

    assert poll(0)["published_since_check"] is None
    assert poll(5) is None
    assert poll(10)["published_since_check"] == 1
    assert etags == [None, '"one"', '"one"']


def test_opt_in_launch_real_service_body_and_api(tmp_path, monkeypatch, caplog):
    calls = []
    db = Database(tmp_path / "official.sqlite3")
    with db.transaction() as c:
        before = list(c.iterdump())
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("home")
    monkeypatch.setattr(launch, "SITE", site)
    monkeypatch.setattr(launch, "create_rngd_app", lambda: create_app(db))
    monkeypatch.setattr(rss_service, "ROOT", tmp_path)
    monkeypatch.setenv("VITE_NCR_RSS", "1")
    caplog.set_level("INFO", logger=rss_service.__name__)

    async def publisher(req):
        calls.append(str(req.url))
        key = next(k for k in LOCAL_FEEDS if SOURCES[k].feed_url == str(req.url))
        if key == "fed_bcreg":
            return httpx.Response(503, request=req)
        return httpx.Response(200, request=req, content=feed(story(key=key)))

    def create_service(folder, **kw):
        return Service(folder, clock=lambda: NOW, transport=httpx.MockTransport(publisher), **kw)

    monkeypatch.setattr(rss_service, "Service", create_service)
    with TestClient(launch.service_app(), base_url="http://127.0.0.1:8321") as client:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and caplog.text.count("RSS ") < 4:
            time.sleep(0.02)
        result = client.get("/rss")
        with db.transaction() as c:
            assert list(c.iterdump()) == before  # core tables unchanged through the full RSS read
        assert client.get("/events").status_code == 200
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        assert result.json()["total"] == 1, (result.json(), calls, caplog.text)
        assert "AAPL/dividend" in caplog.text
        assert LEAD not in result.text and "extra_clues" not in result.text
        assert sorted(calls) == sorted(s.feed_url for s in SOURCES.values())
    # /events advances only the service watermark, independently of the RSS worker.
    with db.transaction() as c:
        after = list(c.iterdump())
    assert len(before) == len(after)
    differences = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    assert len(differences) == 1 and all(
        statement.startswith("INSERT INTO \"service_state\" VALUES(1,'live',")
        for statement in differences[0]
    )
    assert all(v["status"] == "waiting" for v in asyncio.run(rss_service.check_once()).values())
    assert len(calls) == 4


def test_explicit_review_resumes_only_after_interval(tmp_path):
    replies = iter([httpx.Response(403), httpx.Response(200, content=feed(story(key=IJ)))])
    client = Service(
        tmp_path,
        enabled={IJ},
        clock=lambda: NOW,
        transport=httpx.MockTransport(lambda req: next(replies)),
    )
    assert asyncio.run(client.cycle(IJ)) == "review"
    assert not client.cache.resume_after_review(CJ)
    assert client.cache.resume_after_review(IJ)
    assert not client.cache.resume_after_review(IJ)
    assert asyncio.run(client.cycle(IJ)) == "waiting"
    client.clock = lambda: NOW + 60 * MIN
    assert asyncio.run(client.cycle(IJ)) == "received"


def test_revoke_during_request_discards_payload(tmp_path, monkeypatch):
    def publisher(req):
        monkeypatch.setattr(rss_sources, "SOURCES", {})
        return httpx.Response(200, content=feed(story()))

    client = Service(
        tmp_path, enabled={"cdw"}, clock=lambda: NOW, transport=httpx.MockTransport(publisher)
    )
    assert asyncio.run(client.cycle("cdw")) == "disabled"
    assert not client.reports and not client.read()["items"]
    with client.cache.transaction(write=False) as c:
        assert not c.execute("SELECT 1 FROM items").fetchone()


def test_worker_can_continue_after_parser_error(tmp_path, monkeypatch, caplog):
    responses = 0

    def respond(req):
        nonlocal responses
        responses += 1
        if responses == 1:
            raise RuntimeError("DO_NOT_KEEP")
        return httpx.Response(200, content=feed(story()))

    service = Service(
        tmp_path, enabled={"cdw"}, clock=lambda: NOW, transport=httpx.MockTransport(respond)
    )
    ticks = 0

    async def tick(seconds):
        nonlocal ticks
        ticks += 1
        if ticks == 1:
            assert service.read()["sources"][0]["status"] == "failed"
        elif ticks == 2:
            assert responses == 1
            service.clock = lambda: NOW + 5 * MIN
        else:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(service._loop("cdw"))
    assert responses == 2 and ticks == 3
    assert "DO_NOT_KEEP" not in caplog.text
    assert service.read()["total"] == 1 and not service.failed


def test_feed_sample_size_and_untrusted_extra_items():
    items = [story(i, lead=LEAD + "\n\n" + "b" * 3800) for i in range(40)]
    counts, parsed = parse(*items)
    assert counts.unique == counts.bodies == counts.extra_clues == len(parsed.items) == 40
    assert counts.characters == 40 * (len(LEAD) + 3802)
    assert "bbbbbb" not in repr(parsed) and "bbbbbb" not in repr(counts)


@pytest.mark.parametrize(
    ("status", "http", "rows", "bodies", "bad", "expected"),
    [
        ("waiting", None, None, None, {}, "waiting"),
        ("unchanged", 304, None, None, {}, "unchanged"),
        ("retry", None, None, None, {}, "retry"),
        ("received", 200, 0, 0, {}, "empty"),
        ("received", 200, 2, 0, {}, "no_body"),
        ("received", 200, 2, 1, {}, "partial_body"),
        ("received", 200, 2, 2, {"invalid_link": 1}, "partial"),
        ("received", 200, 2, 2, {}, "verified"),
    ],
)
def test_no_false_full_check(status, http, rows, bodies, bad, expected):
    valid = {
        "status": "received",
        "http_status": 200,
        "rejected": {},
        "counts": {"unique": 1, "bodies": 0},
        "cache": {"cached_7d": 0},
    }
    reports = {key: dict(valid) for key in LOCAL_FEEDS}
    reports["cdw"].update(
        status=status,
        http_status=http,
        rejected=bad,
        counts=None if rows is None else {"unique": rows, "bodies": bodies},
    )
    assert rss_service.rss_receipt.outcome("cdw", reports["cdw"]) == expected
    assert rss_service.check_passed(reports) == (expected == "verified")
    reports["fed_bcreg"]["cache"] = None
    assert not rss_service.check_passed(reports)
    assert not rss_service.check_passed({"cdw": reports["cdw"]})


def test_receipt_on_restart_is_bounded_and_never_relabels_a_previous_read(tmp_path):
    sequence = iter(
        [
            httpx.Response(200, content=feed(story()), headers={"ETag": '"sensitive-tag"'}),
            httpx.Response(304),
            httpx.Response(200, content=feed(story(2, lead=""))),
            httpx.Response(503),
        ]
    )

    def run(minutes):
        service = Service(
            tmp_path,
            enabled={"cdw"},
            clock=lambda: NOW + minutes * MIN,
            transport=httpx.MockTransport(lambda request: next(sequence)),
        )
        return asyncio.run(service.cycle("cdw"))

    latest = tmp_path / "checks/cdw.latest.json"
    verified = tmp_path / "checks/cdw.verified.json"
    assert run(0) == "received"
    first = verified.read_bytes()
    row = json.loads(first)
    assert row["cached_7d"] == row["cached_24h"] == row["counts"]["bodies"] == 1
    assert row["counts"]["published_since_check"] is None
    assert row["outcome"] == "verified"
    for secret in [
        "Apple",
        LEAD,
        "DO_NOT_KEEP",
        "sensitive-tag",
        "article-1",
        "AAPL",
        "http://",
        "https://",
    ]:
        assert secret.encode() not in first
    assert run(1) == "waiting" and latest.read_bytes() == first
    assert run(5) == "unchanged" and json.loads(latest.read_bytes())["outcome"] == "unchanged"
    assert run(10) == "received" and json.loads(latest.read_bytes())["outcome"] == "no_body"
    assert run(15) == "retry" and json.loads(latest.read_bytes())["counts"] is None
    assert verified.read_bytes() == first
    assert {p.name for p in latest.parent.iterdir()} == {latest.name, verified.name}


def test_receipt_io_failure_does_not_replay_or_block_cache(tmp_path):
    (tmp_path / "checks").write_text("blocked")
    service = Service(
        tmp_path,
        enabled={"cdw"},
        clock=lambda: NOW,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=feed(story()))),
    )
    assert asyncio.run(service.cycle("cdw")) == "received"
    assert service.reports["cdw"]["cache"] is None
    assert service.read()["total"] == 1 and not service.failed
    assert asyncio.run(service.cycle("cdw")) == "waiting"


def test_fresh_complete_worker_check_and_partial_journal(tmp_path, monkeypatch):
    calls = []

    def respond(req):
        key = next(k for k in LOCAL_FEEDS if SOURCES[k].feed_url == str(req.url))
        calls.append(key)
        if key == "fed_bcreg":
            row = story(key=key, path="20261229a.htm")
        else:
            row = story(key=key)
        bad = (
            story(2, key=CJ, path="../uncategorized/2026/12/22/22.htm")
            if key == CJ and len(calls) > 4
            else ""
        )
        return httpx.Response(200, content=feed(row, bad))

    clock = [NOW]
    monkeypatch.setattr(rss_service, "ROOT", tmp_path)

    def configured(folder, **kw):
        return Service(folder, clock=lambda: clock[0], transport=httpx.MockTransport(respond), **kw)

    monkeypatch.setattr(rss_service, "Service", configured)
    first = asyncio.run(rss_service.check_once())
    assert rss_service.check_passed(first)
    assert first["cdw"]["cache"]["cached_24h"] == 1
    for key in MEDIA:
        assert first[key]["cache"] == {"cached_7d": 0, "cached_24h": 0}
    assert not rss_service.check_passed(asyncio.run(rss_service.check_once()))
    assert len(calls) == 4
    clock[0] += 60 * MIN
    partial = asyncio.run(rss_service.check_once())
    assert partial[CJ]["outcome"] == "partial" and not rss_service.check_passed(partial)
    assert partial[CJ]["counts"]["unique"] == 1 and partial[CJ]["rejected"] == {"invalid_link": 1}
    assert partial["cdw"]["cache"]["cached_7d"] == 1
    assert partial["cdw"]["counts"]["published_since_check"] == 0


def test_transport_failure_receipt_is_not_a_received_sample(tmp_path):
    def fail(request):
        raise httpx.ConnectError("DO_NOT_KEEP", request=request)

    service = Service(tmp_path, enabled={"cdw"}, clock=lambda: NOW, transport=httpx.MockTransport(fail))
    assert asyncio.run(service.cycle("cdw")) == "retry"
    contents = (tmp_path / "checks/cdw.latest.json").read_bytes()
    latest = json.loads(contents)
    assert latest["transport_error"] == "network" and latest["counts"] is None
    assert latest["http_status"] is None and b"DO_NOT_KEEP" not in contents
    assert not (tmp_path / "checks/cdw.verified.json").exists()
