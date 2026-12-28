import json
from datetime import timedelta

import httpx
import pytest

from app import supply_audit as survey
from app.db import time_of
from app.fed_feed import FeedError

AT = time_of("2026-12-27T02:25:00Z")


def test_recent_only_without_titles_and_contact():
    xml = b"""<rss><channel><title>NVDA</title><item><title>private text</title>
    <link>https://nvidianews.nvidia.com/news/some-id</link>
    <pubDate>Sat, 26 Dec 2026 14:00:00 GMT</pubDate></item></channel></rss>"""
    result = survey.summarize(survey.releases(xml, "NVDA-IR"), AT)
    assert result["unique"] == len(result["records"]) == 1
    assert "private text" not in str(result) and "some-id" not in str(result)
    with pytest.raises(FeedError, match="wrong_host"):
        list(survey.releases(xml, "AMD-IR"))
    with pytest.raises(FeedError, match="invalid_xml"):
        list(survey.releases(b"<!DOCTYPE rss>" + xml, "NVDA-IR"))


def test_boundaries_and_duplicate_accessions():
    row = ("abc", "8-K", AT)
    result = survey.summarize(
        [row, row, ("b", "4", AT - timedelta(days=30)), ("c", "4", AT + timedelta(seconds=1))], AT, True
    )
    assert result["unique"] == 3 and result["after_cutoff"] == 1
    assert len(result["records"]) == 1
    with pytest.raises(FeedError, match="conflicting_id"):
        survey.summarize([row, ("abc", "4", AT)], AT, True)
    with pytest.raises(FeedError, match="no_data"):
        survey.summarize([], AT)


def filing():
    return {
        "cik": "0000320193",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "form": ["8-K/A", "4"],
                "accessionNumber": ["0000320193-26-000011", "0000320193-26-000012"],
                "acceptanceDateTime": ["2026-12-25T09:00:00Z", "2026-12-24T09:00:00Z"],
            }
        },
    }


def test_selection_and_malformed_columns():
    doc = filing()

    def rows(k):
        return list(survey.submissions(json.dumps(doc), k))

    with pytest.raises(FeedError, match="wrong_company"):
        rows("AMD")
    assert [r["form"] for r in survey.summarize(rows("AAPL"), AT, True)["records"]] == ["8-K/A", "other"]
    doc["filings"]["recent"]["form"].pop()
    with pytest.raises(ValueError):
        rows("AAPL")


@pytest.mark.parametrize("status", [403, 429, 503])
def test_contact_only_sent_to_sec_and_stop(status):
    seen = []
    contact = "somebody@example.org"

    def handle(r):
        assert (contact in r.headers["User-Agent"]) == (r.url.host == "data.sec.gov")
        seen.append(str(r.url))
        if "CIK0000320193" in str(r.url):
            return httpx.Response(200, json=filing())
        return httpx.Response(status)

    transport = httpx.MockTransport(handle)
    pauses = []
    with httpx.Client(transport=transport) as c:
        assert set(survey.measure(c, AT, "", sec_transport=transport)) == set(survey.FEEDS)
        out = survey.measure(c, AT, contact, pauses.append, transport)
    assert len(seen) == 2 * len(survey.FEEDS) + 2 and pauses == [1, 1]
    assert out["AAPL"]["status"] == "ok" and out["MSFT"]["status"] == f"http_{status}"
    assert out["NVDA"]["status"] == "not_requested" and contact not in str(out)
