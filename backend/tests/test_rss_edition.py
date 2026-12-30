"""RSS 8.2. Offline publisher responses, actual scheduler and isolated SQLite."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from email.utils import format_datetime
from itertools import permutations
from xml.sax.saxutils import escape

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import rss_service, rss_sources
from app.db import stamp
from app.rss_edition import Report, edition
from app.rss_parse import parse_feed
from app.rss_service import LOCAL_FEEDS, Service, attach
from app.rss_sources import SOURCES, Use

I, C, D, F = "insurance_journal", "claims_journal", "cdw", "fed_bcreg"
NOW = datetime(2026, 12, 29, 5, 6, tzinfo=UTC)
M = timedelta(minutes=1)
TITLE = "Ridge Court awards $15 million to Hudson rail workers"


def article(key, number=1, title=TITLE, at=NOW, *, guid=None, update=None):
    source = SOURCES[key]
    suffix = {
        D: f"story-{number}",
        F: "20261228a.htm",
    }.get(key, f"east/2026/12/28/{number}.htm")
    link = f"https://{source.article_host}{source.article_path_prefix}{suffix}"
    updated = f"<atom:updated>{stamp(update)}</atom:updated>" if update else ""
    return (
        f"<item><guid>{guid or number}</guid><title>{escape(title)}</title><link>{link}</link>"
        f"<pubDate>{format_datetime(at)}</pubDate>{updated}"
        "<description>secret-test-body</description></item>"
    )


def xml(*items):
    return (
        '<rss xmlns:atom="http://www.w3.org/2005/Atom"><channel>' + "".join(items) + "</channel></rss>"
    ).encode()


class Rig:
    def __init__(self, folder, feeds):
        self.folder = folder
        self.feeds = feeds
        self.calls = []
        self.now = NOW
        self.server = self.open()

    def open(self):
        return Service(
            self.folder,
            enabled=LOCAL_FEEDS,
            clock=lambda: self.now,
            transport=httpx.MockTransport(self.respond),
        )

    def respond(self, request):
        key = next(k for k, s in SOURCES.items() if s.feed_url == str(request.url))
        self.calls.append(key)
        feed = self.feeds[key]
        if isinstance(feed, int):
            return httpx.Response(feed)
        return httpx.Response(200, content=xml(*feed), headers={"ETag": '"opaque"'})

    def run(self, key):
        return asyncio.run(self.server.cycle(key))

    def read(self):
        return self.server.local_edition()


def one(key, title=TITLE, at=NOW, number=1):
    parsed = parse_feed(key, xml(article(key, number, title, at)), received_at=NOW, enabled=LOCAL_FEEDS)
    return Report(parsed.items[0])


def merge(rows):
    return edition(
        [r for r in rows if r.item.source_key in (D, F)],
        [r for r in rows if r.item.source_key not in (D, F)],
        enabled=LOCAL_FEEDS,
        now=NOW,
    )


@pytest.mark.parametrize(("size", "shown"), [(0, 0), (1, 1), (6, 5)])
def test_global_limit_ties_and_shared_ids(tmp_path, size, shown):
    feeds = {key: [] for key in (D, I, C)}
    for i in range(size):
        key = (D, I, C)[i % 3]
        feeds[key].append(article(key, i // 3 + 1, f"Bulletin {i}", NOW - (5 - i) // 2 * M))
    for order in permutations(feeds):
        rig = Rig(tmp_path / "".join(order), feeds)
        for key in order:
            assert rig.run(key) == "received"
        result = rig.read()
        assert (len(result.events), len(result.top)) == (size, shown)
        if size == 6:
            assert [event[0].item.title for event in result.events] == [
                "Bulletin 5",
                "Bulletin 4",
                "Bulletin 3",
                "Bulletin 2",
                "Bulletin 0",
                "Bulletin 1",
            ]
            assert result.counts()["by_source"] == {D: 2, I: 2, C: 2}


def test_merge_before_limit_even_if_newest_report_is_a_repeat(tmp_path):
    feeds = {
        D: [article(D, i, f"Event {i}", NOW - i * M) for i in range(1, 7)],
        I: [article(I, 1, TITLE, NOW - 60 * M)],
        C: [article(C)],
    }
    rig = Rig(tmp_path, feeds)
    for key in (C, D, I):
        rig.run(key)
    result = rig.read()
    assert result.counts() == {
        "by_source": {D: 6, I: 1, C: 1},
        "articles": 8,
        "overlap": 1,
        "candidates": 7,
        "top": 5,
    }
    assert [event[0].item.title for event in result.top] == [f"Event {i}" for i in range(1, 6)]
    assert [r.item.source_key for r in result.events[-1]] == [I, C]


def test_three_credits_original_offsets_and_first_release(tmp_path):
    first = (NOW - 90 * M).astimezone(timezone(-5 * 60 * M))
    second = (NOW - 30 * M).astimezone(timezone(9 * 60 * M))
    title = "Ridge Court  awards $15M to Hudson rail workers"
    rig = Rig(
        tmp_path,
        {
            I: [article(I, title=title, at=first)],
            C: [article(C, at=second)],
            D: [article(D)],
            F: [article(F)],
        },
    )
    for key in (D, F, C, I):
        assert rig.run(key) == "received"
    (event,) = rig.read().events
    assert [r.item.publisher for r in event] == [SOURCES[k].publisher for k in (I, C, D)]
    assert [r.ai_authored for r in event] == [None, None, True]
    assert [r.item.publisher_time for r in event] == [format_datetime(t) for t in (first, second, NOW)]
    assert [r.item.published_at for r in event] == [stamp(t) for t in (first, second, NOW)]
    assert all(r.item.received_at == stamp(NOW) for r in event)
    assert event[0].item.title == title
    assert event[0].item.url == "https://www.insurancejournal.com/news/east/2026/12/28/1.htm"
    assert len({r.item.url for r in event}) == 3
    assert rig.server.read()["total"] == 1


@pytest.mark.parametrize(
    "other",
    [
        TITLE.replace("15", "1.5"),
        TITLE.replace("15", "-15"),
        TITLE.replace("$", "€"),
        TITLE.replace("million", "billion"),
        TITLE.replace("awards", "denies"),
        TITLE.replace("awards", "may award"),
        TITLE.replace("awards", "does not award"),
        TITLE.replace("Ridge", "South"),
        TITLE.replace("Hudson", "Northeast"),
        TITLE + " in 2027",
        TITLE + " on appeal",
        "Hudson workers win compensation worth $15M",
    ],
)
def test_do_not_hide_changed_terms_or_ambiguous_same_topic(other):
    assert len(merge([one(I), one(C, other)]).events) == 2


def test_award_voice_preserves_court_amount_beneficiary_and_qualifiers():
    passive = "Hudson rail workers awarded $15M by Ridge Court"
    primary = one(I)
    second = one(C, passive)
    assert merge([primary, second]).counts()["overlap"] == 1
    for changed in (
        passive.replace("Ridge", "Lake"),
        passive.replace("workers", "passengers"),
        passive.replace("$15M", "$16M"),
        passive.replace("awarded", "could be awarded"),
        passive + " on appeal",
    ):
        assert merge([primary, one(C, changed)]).counts()["overlap"] == 0


def test_never_force_an_ambiguous_match_or_merge_syndicated_short_labels():
    assert len(merge([one(I, "Weekly news"), one(C, "Weekly news")]).events) == 2
    ambiguous = [one(I), one(I, number=2), one(C)]
    for order in permutations(ambiguous):
        assert len(merge(order).events) == 3


def test_24h_exclusive_and_no_future_or_unchecked_dates():
    a = one(I, at=NOW - 1440 * M)
    b = one(C, at=NOW - 1440 * M + timedelta(seconds=1))
    c = one(D)
    future = replace(c, item=replace(c.item, received_at=stamp(NOW + M)))
    assert merge([a, b, future]).events == ((b,),)
    assert merge([a, b, c]).events == ((b, c),)
    assert merge([replace(c, item=replace(c.item, published_at=stamp(NOW + M)))]).events == ()


@pytest.mark.parametrize("key", [I, C])
def test_same_url_guid_alias_correction_stale_update_and_expiry(tmp_path, key):
    first = article(key)
    rig = Rig(tmp_path, {key: [first, first, article(key, guid=2)]})
    rig.run(key)
    ((row,),) = rig.read().events
    assert row.revision == 1
    rig.now += 60 * M
    rig.feeds[key] = [article(key, 3, "Court grants appeal", rig.now, guid=2, update=rig.now)]
    rig.run(key)
    ((revised,),) = rig.read().events
    assert revised.revision == 2 and revised.item.url.endswith("/3.htm")
    assert revised.item.published_at == revised.item.received_at == stamp(NOW)
    assert revised.item.publisher_time == format_datetime(NOW)
    rig.now += 60 * M
    rig.feeds[key] = [first]
    rig.run(key)
    assert rig.read().events == ((revised,),)
    rig.now = NOW + 1440 * M
    assert not rig.read().events


def test_feed_and_public_rights_are_separate_and_revocable(tmp_path, monkeypatch):
    rig = Rig(tmp_path, {I: [article(I)], D: [article(D)]})
    rig.run(I)
    rig.run(D)
    assert rig.read().counts()["overlap"] == 1
    assert not edition([one(I)], [one(D)], enabled=LOCAL_FEEDS, now=NOW).events
    assert not edition([], [one(I)], enabled=frozenset({C}), now=NOW).events
    for change in (
        {"url": "https://www.insurancejournal.com/news/east/2026/02/30/1.htm"},
        {"publisher": "Wrong outlet"},
        {"source_key": C},
        {"url": one(C).item.url},
    ):
        assert not merge([Report(replace(one(I).item, **change))]).events
    for key, use in (
        (I, Use.ATTRIBUTED_FEED),
        (I, Use.FETCH),
        (D, Use.DISPLAY_TITLE),
        (D, Use.STORE_TITLE),
    ):
        source = SOURCES[key]
        policies = {op: url for op, url in source.evidence.items() if op != use}
        with monkeypatch.context() as patch:
            patch.setattr(
                rss_sources, "SOURCES", dict(SOURCES) | {key: replace(source, evidence=policies)}
            )
            assert rig.read().counts()["by_source"] == {D if key == I else I: 1}


def test_failed_feed_is_isolated_and_restart_does_not_restore_titles(tmp_path, caplog):
    marker = "PrivateMemoryHeadline"
    rig = Rig(tmp_path, {I: [article(I, title=marker)], C: [article(C)], D: [article(D)]})
    for key in (D, I, C):
        rig.run(key)
    assert rig.read().counts()["articles"] == 3
    with TestClient(attach(FastAPI(), rig.server)) as client:
        wire = client.get("/rss")
        assert wire.status_code == 200 and wire.json()["total"] == 1
        assert marker not in wire.text and "/news/east/" not in wire.text
        assert not client.get("/rss/edition").is_success
    assert not rig.server._pages
    rig.server = rig.open()
    assert rig.run(I) == "waiting"
    assert rig.read().counts()["by_source"] == {D: 1}
    rig.now += 60 * M
    for key in (I, C):
        rig.run(key)
    rig.feeds[I] = 403
    rig.now += 60 * M
    assert rig.run(I) == "review"
    assert rig.read().counts()["by_source"] == {D: 1, C: 1}
    rig.feeds[C] = []
    rig.run(C)
    assert rig.read().counts()["by_source"] == {D: 1}
    assert marker not in caplog.text + json.dumps(rig.server.reports)
    for path in tmp_path.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            for value in [marker.encode(), b"/news/east/", b"secret-test-body"]:
                assert value not in data


def test_conflicting_aliases_do_not_publish_the_wrong_article(tmp_path):
    rig = Rig(tmp_path, {I: [article(I), article(I, 2, "Another event")], D: [article(D)]})
    rig.run(I)
    rig.run(D)
    rig.now += 60 * M
    rig.feeds[I] = [article(I, 2, guid=1)]
    assert rig.run(I) == "cache_error"
    assert rig.read().counts()["by_source"] == {D: 1}


def test_counts_only_receipt_partial_and_repeat(monkeypatch, tmp_path):
    rig = Rig(
        tmp_path / "rss-local",
        {D: [article(D)], I: [article(I)], C: [article(C), "<item/>"], F: [article(F)]},
    )
    monkeypatch.setattr(rss_service, "ROOT", tmp_path)
    monkeypatch.setattr(rss_service, "Service", lambda *args, **kw: rig.open())
    report = asyncio.run(rss_service.check_once(include_edition=True))
    actual = report["edition"]
    assert actual["by_source"] == {D: 1, I: 1, C: 1}
    assert actual["articles"] == 3 and actual["candidates"] == 1 and actual["overlap"] == 2
    assert actual["received"] == sorted(LOCAL_FEEDS)
    assert not actual["all_verified"]
    assert report["feeds"][C]["outcome"] == "partial"
    assert sorted(rig.calls) == sorted(LOCAL_FEEDS)
    receipt = tmp_path / "rss-local" / "checks" / "edition.latest.json"
    assert json.loads(receipt.read_text()) == actual
    assert TITLE not in json.dumps(report)
    assert "/news/" not in receipt.read_text()
    again = asyncio.run(rss_service.check_once(include_edition=True))
    assert again["edition"]["received"] == [] and not again["edition"]["all_verified"]
    assert json.loads(receipt.read_text()) == actual and len(rig.calls) == 4


def test_cached_read_also_sorts_globally_before_limit(tmp_path, monkeypatch):
    # Hypothetical storage grant for synthetic data only, never a runtime policy change.
    source = SOURCES[I]
    policy = {op: source.evidence[Use.FETCH] for op in (Use.FETCH, Use.STORE_TITLE, Use.DISPLAY_TITLE)}
    monkeypatch.setattr(rss_sources, "SOURCES", dict(SOURCES) | {I: replace(source, evidence=policy)})
    rig = Rig(
        tmp_path,
        {
            D: [article(D, i, f"Old {i}", NOW - i * M) for i in range(1, 7)]
            + [article(D, 7, TITLE, NOW - 7 * M)],
            I: [article(I, 1, "Newest"), article(I, 2, TITLE, NOW - M)],
        },
    )
    assert rig.run(D) == rig.run(I) == "received"
    data = rig.server.read()
    assert data["total"] == 8  # 7 + 2 articles minus a single overlapping report.
    assert [r["title"] for r in data["items"]] == ["Newest", "Old 1", "Old 2", "Old 3", "Old 4"]
    assert rig.read().counts()["overlap"] == 1
    rig.server = rig.open()
    assert rig.server.read() == data


def test_withdrawn_before_response(tmp_path, monkeypatch):
    def withdraw(request):
        source = SOURCES[I]
        monkeypatch.setattr(
            rss_sources,
            "SOURCES",
            dict(SOURCES) | {I: replace(source, evidence={Use.FETCH: source.evidence[Use.FETCH]})},
        )
        return httpx.Response(200, content=xml(article(I)))

    service = Service(
        tmp_path, enabled=LOCAL_FEEDS, clock=lambda: NOW, transport=httpx.MockTransport(withdraw)
    )
    assert asyncio.run(service.cycle(I)) == "received"
    assert not service.local_edition().events and not service._pages


def test_removed_article_cannot_reappear_from_a_previous_page(tmp_path):
    rig = Rig(tmp_path, {I: [article(I), article(I, 2, "Unrelated")]})
    rig.run(I)
    rig.now += 60 * M
    rig.feeds[I] = [article(I, 2, "Unrelated")]
    rig.run(I)
    ((current,),) = rig.read().events
    assert current.item.title == "Unrelated" and current.revision == 1
    assert all("1.htm" not in value for _, value, _ in rig.server._pages[I].aliases)


def test_two_equal_titles_and_one_paraphrase_in_anonymous_sample(tmp_path):
    # 7.0-C I12/C3 and I20/C4 have identical titles. I25/C5 is a human-only
    # association. These are synthetic labels on the observed ET clock, not raw text.
    feeds = {I: [], C: []}
    eastern = timezone(-5 * 60 * M)
    for key, number, clock, title in (
        (I, 12, "08:34:18", "Storm cancels regional air service in Northern Plains"),
        (C, 3, "10:00:42", "Storm cancels regional air service in Northern Plains"),
        (I, 20, "03:00:54", TITLE),
        (C, 4, "01:00:44", TITLE),
        (I, 25, "01:00:33", "Hudson group appeals proposed class settlement"),
        (C, 5, "01:00:44", "Court receives appeal over Hudson settlement proposal"),
    ):
        at = datetime.fromisoformat(f"2026-12-28T{clock}").replace(tzinfo=eastern)
        feeds[key].append(article(key, number, title, at))
    rig = Rig(tmp_path, feeds)
    rig.run(C)
    rig.run(I)
    events = rig.read().events
    assert [[(r.item.source_key, r.item.item_id) for r in ev] for ev in events] == [
        [(I, "12"), (C, "3")],
        [(C, "4"), (I, "20")],
        [(C, "5")],
        [(I, "25")],
    ]
    assert events[0][0].item.published_at == "2026-12-28T13:34:18.000000Z"


def test_claims_newsfeed_path_mix_preserves_release_boundary(tmp_path):
    # Path counts and dates from the visible feed, synthetic titles, IDs and URLs.
    old = NOW - 7 * 1440 * M
    rows = [article(C, n, f"News {n}") for n in range(1, 9)]
    rows += [article(C, n, f"News {n}", old).replace("/news/east/", "/news/") for n in (9, 10)]
    rows += [article(C, n, f"News {n}", old) for n in range(11, 15)]
    rows += [
        article(C, 15, "Uncategorized", old).replace(
            "/news/east/2026/12/28/", "/uncategorized/2026/12/22/"
        )
    ]
    rig = Rig(tmp_path, {C: rows})
    assert rig.run(C) == "received"
    report = rig.server.reports[C]
    assert report["counts"]["unique"] == 15 and report["rejected"] == {}
    assert report["counts"]["published_24h"] == 8
    assert len(rig.read().events) == 8 and rig.server.read()["total"] == 0
    assert report["cache"] == {"cached_24h": 0, "cached_7d": 0}


@pytest.mark.parametrize(
    ("key", "path"),
    [
        (I, "uncategorized/2026/12/28/1.htm"),
        (C, "uncategorized/2026/02/30/1.htm"),
        (C, "uncategorized/east/2026/12/28/1.htm"),
        (C, "uncategorized/2026/12/28/1.htm?redirect=other"),
        (C, "uncategorized/2026/12/28/1.htm#other"),
        (C, "uncategorized/2026/12/28/one.htm"),
        (C, "news/../uncategorized/2026/12/28/1.htm"),
        (C, "uncategorized/2026/12/28/1.html"),
        (C, "unreviewed/2026/12/28/1.htm"),
    ],
)
def test_claims_exception_is_not_a_wildcard(key, path):
    bad = article(key).replace("news/east/2026/12/28/1.htm", path)
    good = article(C).replace("/news/east/", "/uncategorized/")
    batch = parse_feed(C, xml(good), received_at=NOW, enabled=LOCAL_FEEDS)
    assert merge([Report(batch.items[0])]).counts()["articles"] == 1
    parsed = parse_feed(key, xml(bad), received_at=NOW, enabled=LOCAL_FEEDS)
    assert parsed.rejected == {"invalid_link": 1} and not parsed.items
