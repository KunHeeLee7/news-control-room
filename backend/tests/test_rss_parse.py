"""Synthetic RSS and Atom documents only. Parsing never needs a DB or a live feed."""

import asyncio
from dataclasses import asdict
from xml.sax.saxutils import escape

import httpx
import pytest

from app.rss_fetch import MAX_BYTES, fetch_feed
from app.rss_parse import FeedParseError, parse_feed

AT = "2026-12-28T06:52:00Z"
ACTIVE = {"cdw", "fed_bcreg"}
STORY = "https://capitaldatawire.com/stories/example-1"
BOARD = "https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261221a.htm"
DATE = "Sun, 27 Dec 2026 12:02:09 GMT"
ATOM = "http://www.w3.org/2005/Atom"


def rss(*items):
    return (
        f'<rss version="2.0" xmlns:atom="{ATOM}"><channel><title>Untrusted</title>'
        + "".join(items)
        + "</channel></rss>"
    ).encode()


def item(title="News", url=STORY, date=DATE, extra=""):
    return (
        f"<item><title>{title}</title><link>{escape(url)}</link><pubDate>{date}</pubDate>{extra}</item>"
    )


def atom(*entries):
    return (f'<feed xmlns="{ATOM}">' + "".join(entries) + "</feed>").encode()


def entry(published="2026-12-27T07:02:09-05:00", updated="2026-12-28T03:30:00Z", link=None):
    if link is None:
        link = f'<link rel="alternate" type="text/html" href="{STORY}"/>'
    return (
        "<entry><title>Market update</title><id>urn:story:1</id>"
        '<link rel="self" href="https://example.org/entry"/>'
        f"{link}<published>{published}</published><updated>{updated}</updated></entry>"
    )


def parse(data, key="cdw", at=AT):
    return parse_feed(key, data, received_at=at, enabled=ACTIVE)


def test_rss_keeps_a_bodyless_title_and_uses_registered_publisher():
    doc = rss(item("  A &amp; B\n &lt; 4%  ", extra='<guid isPermaLink="false">id-1</guid>'))
    result = parse(doc)
    assert result.format == "rss" and not result.rejected
    (row,) = result.items
    assert asdict(row) == {
        "source_key": "cdw",
        "publisher": "Capital Data Wire",
        "item_id": "id-1",
        "title": "A & B < 4%",
        "url": STORY,
        "published_at": "2026-12-27T12:02:09.000000Z",
        "updated_at": None,
        "received_at": "2026-12-28T06:52:00.000000Z",
        "publisher_time": DATE,
    }


def test_fed_uses_checked_link_as_id_when_rss_guid_is_absent():
    result = parse(rss(item(url=BOARD, date="Mon, 21 Dec 2026 16:00:00 EST")), "fed_bcreg")
    (row,) = result.items
    assert row.publisher == "Federal Reserve Board" and row.source_key == "fed_bcreg"
    assert row.item_id == row.url == BOARD
    assert row.published_at == "2026-12-21T21:00:00.000000Z"


def test_rss_ignores_body_and_keeps_item_update_separate_from_publication():
    extra = (
        "<atom:updated>2026-12-28T06:30:00.012Z</atom:updated>"
        "<description><![CDATA[<script>private()</script>]]></description>"
        "<author>private</author><source>private</source>"
    )
    (row,) = parse(rss(item(extra=extra))).items
    assert row.published_at == "2026-12-27T12:02:09.000000Z"
    assert row.updated_at == "2026-12-28T06:30:00.012000Z"
    assert "private" not in str(asdict(row))


def test_atom_is_selected_by_root_even_for_an_rss_source():
    result = parse(atom(entry()))
    assert result.format == "atom"
    (row,) = result.items
    assert row.item_id == "urn:story:1" and row.url == STORY
    assert row.published_at == "2026-12-27T12:02:09.000000Z"
    assert row.updated_at == "2026-12-28T03:30:00.000000Z"


def test_prefixed_atom_and_default_alternate():
    feed = (
        f'<a:feed xmlns:a="{ATOM}"><a:entry><a:id>atom-id</a:id>'
        f'<a:link href="{STORY}"/><a:title>Example</a:title>'
        "<a:published>2026-12-28T15:52:00+09:00</a:published></a:entry></a:feed>"
    )
    (row,) = parse(feed.encode()).items
    assert row.published_at == row.received_at and row.updated_at is None


@pytest.mark.parametrize("data", [rss(), atom()])
def test_empty_feed_is_distinct_from_invalid_xml(data):
    result = parse(data)
    assert not result.items and not result.rejected


def test_mixed_batch_keeps_valid_neighbors_and_reports_categories_without_raw_input():
    doc = rss(
        item("First"),
        item("Missing publication", date=""),
        item("private", url="https://other.example/private"),
        item("Future", date="Mon, 28 Dec 2026 06:52:01 GMT"),
        item("Bad day", date="Thu, 31 Feb 2026 09:00:00 GMT"),
        item("Last", url=STORY + "-2"),
    )
    report = parse(doc)
    assert [r.title for r in report.items] == ["First", "Last"]
    assert report.rejected == {"invalid_published": 2, "invalid_link": 1, "future_published": 1}
    assert "private" not in repr(report)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://capitaldatawire.com/stories/",
        STORY.replace("https:", "http:"),
        STORY.replace("com/", "com.example/"),
        STORY.replace("https://", "https://user@"),
        STORY.replace(".com/", ".com:9443/"),
        STORY.replace("stories/", "announcements/"),
        STORY + "/../admin",
        STORY + "%2Fextra",
        STORY + "?next=other",
        STORY + "#section",
        "//capitaldatawire.com/stories/a",
        "javascript:void(0)",
        BOARD,
    ],
)
def test_only_own_story_links_are_accepted(url):
    assert parse(rss(item(url=url))).rejected == {"invalid_link": 1}


@pytest.mark.parametrize(
    "url",
    [STORY, BOARD.replace("bcreg", "monetary"), BOARD + "/extra", BOARD.replace("20261221", "other")],
)
def test_fed_banking_links_cannot_be_replaced_with_other_releases(url):
    assert parse(rss(item(url=url)), "fed_bcreg").rejected == {"invalid_link": 1}


@pytest.mark.parametrize(
    "title",
    [
        "",
        "    ",
        "<script>bad()</script>",
        "<![CDATA[<img src=x onerror=bad()>]]>",
        "&lt;script&gt;bad()&lt;/script&gt;",
        "&amp;lt;script&amp;gt;bad()",
    ],
)
def test_unusable_or_html_title_excludes_only_that_entry(title):
    result = parse(rss(item(title), item("Good")))
    assert result.rejected == {"invalid_title": 1}
    assert [r.title for r in result.items] == ["Good"]


@pytest.mark.parametrize(
    "date",
    [
        "",
        "Sun, 27 Dec 2026 12:02:09",
        "Sun, 27 Dec 2026 12:02:09 +0060",
        "Sun, 27 Dec 2026 12:02:09 +2400",
        DATE + " junk",
        "Sun, 27 Dec 2026 12:02:09 BAD",
    ],
)
def test_rss_never_substitutes_updated_or_received_for_bad_pubdate(date):
    doc = rss(item(date=date, extra="<atom:updated>2026-12-27T12:02:09Z</atom:updated>"))
    assert parse(doc).rejected == {"invalid_published": 1}


@pytest.mark.parametrize(
    "published",
    [
        "",
        "2026-12-27",
        "2026-12-27T12:02:09",
        "2026-12-27T12:02:09+01:60",
        "0001-01-01T00:00:00+01:00",
        "2026-02-29T03:00:00Z",
    ],
)
def test_atom_does_not_treat_updated_as_published(published):
    result = parse(atom(entry(published=published), entry()))
    assert len(result.items) == 1 and result.rejected == {"invalid_published": 1}


@pytest.mark.parametrize("updated", ["not-a-date", "2026-12-26T00:00:00Z", "2026-12-30T00:00:00Z"])
def test_invalid_update_does_not_change_the_publication(updated):
    assert parse(atom(entry(updated=updated))).rejected == {"invalid_updated": 1}


@pytest.mark.parametrize(
    "link",
    [
        "",
        f'<link rel="enclosure" href="{STORY}"/>',
        '<link href="https://example.org/article"/>',
        f'<link href="{STORY}"/><link href="{STORY}-2"/>',
    ],
)
def test_atom_excludes_entries_without_one_unambiguous_article_link(link):
    assert parse(atom(entry(link=link))).rejected == {"invalid_link": 1}


def test_ambiguous_rss_fields_are_not_silently_accepted():
    result = parse(rss(item(extra=f"<link>{STORY}-2</link>"), item(extra="<title>Other</title>")))
    assert result.rejected == {"invalid_link": 1, "invalid_title": 1}


@pytest.mark.parametrize(
    "doc",
    [
        b"<rss>",
        b"<rss>\xff</rss>",
        b'<?xml version="1.0" encoding="unknown"?><rss/>',
        b"<!DOCTYPE rss><rss><channel/></rss>",
        b'<!DOCTYPE rss SYSTEM "https://example.org/dtd"><rss><channel/></rss>',
        b'<!DOCTYPE rss [<!ENTITY a "unused">]><rss><channel/></rss>',
        '<!DOCTYPE rss [<!ENTITY a SYSTEM "file:///unused">]><rss><channel/></rss>'.encode("utf-16"),
        b"<rss><channel><item>&unknown;</item></channel></rss>",
    ],
)
def test_malformed_xml_and_dtd_reject_the_whole_document(doc):
    with pytest.raises(FeedParseError, match="^invalid_xml$"):
        parse(doc)


@pytest.mark.parametrize(
    "doc", [b"<html/>", b"<rss/>", b"<rss><channel/><channel/></rss>", b'<feed xmlns="urn:other"/>']
)
def test_wrong_envelope_is_not_a_successful_empty_feed(doc):
    with pytest.raises(FeedParseError, match="^wrong_feed$"):
        parse(doc)


def test_disabled_and_unknown_sources_are_rejected_before_parsing():
    with pytest.raises(FeedParseError, match="^not_allowed$"):
        parse_feed("cdw", b"bad", received_at=AT)
    with pytest.raises(FeedParseError, match="^not_allowed$"):
        parse_feed("other", b"bad", enabled={"other"}, received_at=AT)


@pytest.mark.parametrize("value,error", [(None, TypeError), ("2026-12-28T06:52:00", ValueError)])
def test_receipt_time_must_be_explicit_with_timezone(value, error):
    with pytest.raises(error):
        parse(rss(item()), at=value)


def test_financial_comparison_is_not_an_html_tag():
    (row,) = parse(rss(item("EPS &lt; Forecast &amp; sales &gt; guidance"))).items
    assert row.title == "EPS < Forecast & sales > guidance"


def test_feed_update_cannot_stand_in_for_missing_item_date():
    doc = atom(entry().replace("<published>2026-12-27T07:02:09-05:00</published>", ""))
    doc = doc.replace(b"<entry>", b"<updated>2026-12-28T06:00:00Z</updated><entry>")
    assert parse(doc).rejected == {"invalid_published": 1}


def test_missing_atom_id_and_conflicting_rss_ids_do_not_get_a_new_identity():
    missing = entry().replace("<id>urn:story:1</id>", "")
    assert parse(atom(missing)).rejected == {"invalid_id": 1}
    assert parse(rss(item(extra="<guid>1</guid><guid>2</guid>"))).rejected == {"invalid_id": 1}


def test_oversized_input_is_rejected_before_parsing():
    with pytest.raises(FeedParseError, match="^too_large$"):
        parse(b"x" * (MAX_BYTES + 1))


def test_mock_http_to_parser_keeps_two_valid_items_and_never_follows_links():
    requests = []

    def respond(request):
        requests.append(str(request.url))
        payload = rss(
            item("First", extra="<guid>one</guid>"),
            item("Other host", url="https://example.org/other"),
            item("No publication", date=""),
            item("Second", url=STORY + "-2", extra="<guid>two</guid>"),
        )
        return httpx.Response(200, content=payload, headers={"Content-Type": "application/rss+xml"})

    result = asyncio.run(fetch_feed("cdw", enabled=ACTIVE, transport=httpx.MockTransport(respond)))
    report = parse(result.body)
    assert [row.item_id for row in report.items] == ["one", "two"]
    assert report.rejected == {"invalid_published": 1, "invalid_link": 1}
    assert requests == ["https://capitaldatawire.com/feeds/main.rss"]
