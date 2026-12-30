"""Exercise the two-feed command without reaching providers or service storage."""

import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest

from app import rss_probe as probe
from app.rss_sources import SOURCES

NOW = datetime(2026, 12, 28, 6, tzinfo=UTC)
CDW = "https://capitaldatawire.com/stories/"
FED = "https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261221a.htm"
AT = "Mon, 28 Dec 2026 03:00:00 GMT"


def rss(*items):
    return ("<rss><channel>" + "".join(items) + "</channel></rss>").encode()


def item(url, date=AT, title="Headline"):
    return (
        f"<item><title>{title}</title><link>{url}</link><pubDate>{date}</pubDate>"
        "<description>private detail</description></item>"
    )


def exercise(cdw, fed):
    replies = {SOURCES["cdw"].feed_url: cdw, SOURCES["fed_bcreg"].feed_url: fed}
    calls = []

    def handle(request):
        url = str(request.url)
        calls.append(url)
        response = replies[url]
        if isinstance(response, Exception):
            raise response
        if isinstance(response, bytes):
            return httpx.Response(200, content=response)
        return response

    report = asyncio.run(probe.measure(transport=httpx.MockTransport(handle), clock=lambda: NOW))
    assert sorted(calls) == sorted(replies)
    assert "private" not in json.dumps(report)
    return report["sources"]["cdw"], report["sources"]["fed_bcreg"]


def test_counts_latest_sample_and_window_are_derived_from_valid_urls_only():
    data = rss(
        item(CDW + "a", "Sun, 27 Dec 2026 06:00:00 GMT"),
        item(CDW + "b", title="Latest"),
        item(CDW + "b", "Mon, 28 Dec 2026 01:30:00 GMT", "Earlier"),
        item(CDW + "c", "Sun, 27 Dec 2026 06:00:01 GMT"),
        item("https://example.org/other", title="private invalid"),
        item(CDW + "d", "Tue, 29 Dec 2026 00:00:00 GMT"),
    )
    market, board = exercise(data, rss(item(FED, "Mon, 21 Dec 2026 21:00:00 GMT")))
    assert market["http_status"] == 200 and market["status"] == "received"
    assert (market["total"], market["accepted"], market["unique_urls"], market["last_24h_urls"]) == (
        6,
        4,
        3,
        2,
    )
    assert market["rejected"] == {"invalid_link": 1, "future_published": 1}
    assert market["latest_at"] == "2026-12-28T03:00:00.000000Z"
    assert market["sample"]["title"] == "Latest" and market["sample"]["url"] == CDW + "b"
    assert market["sample"]["publisher"] == "Capital Data Wire" and market["sample"]["ai_authored"]
    assert "Earlier" not in str(market)
    assert board["latest_at"] == "2026-12-21T21:00:00.000000Z"
    assert board["last_24h_urls"] == 0 and board["sample"]["url"] == FED
    assert board["sample"]["publisher"] == "Federal Reserve Board"


def test_rolling_windows_exclude_left_boundary_count_each_url_once_and_keep_bursts():
    dates = [
        ("outside", "Sun, 27 Dec 2026 06:00:00 GMT"),
        ("six", "Mon, 28 Dec 2026 00:00:00 GMT"),
        ("one", "Mon, 28 Dec 2026 05:00:00 GMT"),
        ("same", "Mon, 28 Dec 2026 05:00:01 GMT"),
        ("other", "Mon, 28 Dec 2026 05:00:01 GMT"),
        ("now", "Mon, 28 Dec 2026 06:00:00 GMT"),
        ("same", "Sun, 27 Dec 2026 16:00:00 GMT"),
    ]
    market, board = exercise(rss(*(item(CDW + key, date) for key, date in dates)), rss(item(FED)))
    assert [market[f"last_{n}h_urls"] for n in (1, 6, 24)] == [3, 4, 5]
    assert market["unique_urls"] == 6
    assert market["oldest_at"] == "2026-12-27T06:00:00.000000Z"
    assert market["last_24h_active_hours"] == 3
    assert market["last_24h_median_gap_seconds"] == 1800
    assert market["last_24h_max_gap_seconds"] == 18000
    assert board["last_24h_active_hours"] == 1
    assert board["last_24h_median_gap_seconds"] is board["last_24h_max_gap_seconds"] is None


@pytest.mark.parametrize(
    "problem,code",
    [
        (httpx.ConnectError("private message"), "network"),
        (httpx.ReadTimeout("private timeout"), "timeout"),
        (httpx.Response(403), "http_403"),
        (httpx.Response(503, headers={"Retry-After": "900"}), "http_503"),
        (b"<rss>", "invalid_xml"),
    ],
)
def test_failed_source_is_unmeasured_while_other_can_be_empty(problem, code):
    market, board = exercise(problem, rss())
    assert market["error"] == code and market["total"] is None
    assert market["unique_urls"] is None and market["accepted"] is None
    assert market["rejected"] is None and market["last_24h_urls"] is None
    assert market["sample"] is None and market["latest_at"] is None
    assert board["status"] == "received" and board["total"] == board["unique_urls"] == 0
    assert board["sample"] is None and board["rejected"] == {}
    for field in ("last_1h_urls", "last_6h_urls", "last_24h_urls", "last_24h_active_hours"):
        assert market[field] is None and board[field] == 0


def test_all_rejected_is_measurable_but_not_a_success():
    market, board = exercise(rss(item(CDW + "one", "")), rss(item(FED)))
    assert market["error"] == "no_valid_items" and market["total"] == 1
    assert market["rejected"] == {"invalid_published": 1} and market["accepted"] == 0
    assert market["sample"] is None and board["accepted"] == 1


def test_no_network_without_explicit_live_flag(monkeypatch):
    monkeypatch.setattr(probe, "measure", lambda **kw: pytest.fail("should not run"))
    with pytest.raises(SystemExit) as exc:
        probe.main([])
    assert exc.value.code == 2


@pytest.mark.parametrize("bad,expected", [(False, 0), (True, 1)])
def test_cli_reports_both_even_on_partial_failure(bad, expected, monkeypatch, capsys, tmp_path):
    market, board = exercise(
        rss(item(CDW + "article")), httpx.ConnectError("offline") if bad else rss(item(FED))
    )

    async def fake_measure():
        return {
            "checked_at": NOW.isoformat(),
            "sources": {"cdw": market, "fed_bcreg": board},
        }

    monkeypatch.setattr(probe, "measure", fake_measure)
    monkeypatch.setattr(probe, "REPORT_DIR", tmp_path)
    assert probe.main(["--live"]) == expected
    output = capsys.readouterr()
    assert set(json.loads(output.out)["sources"]) == {"cdw", "fed_bcreg"}
    assert "Headline" in output.out
    (path,) = tmp_path.glob("*.json")
    assert path.name in output.err
    raw = path.read_text(encoding="utf-8")
    assert all(word not in raw for word in ("Headline", "sample", "private", "https://"))
    saved = json.loads(raw)
    assert saved["sources"]["cdw"]["last_6h_urls"] == 1
    assert saved["sources"]["fed_bcreg"]["last_6h_urls"] == (None if bad else 1)
    assert probe.main(["--live"]) == expected
    assert len(list(tmp_path.glob("*.json"))) == 2 and not list(tmp_path.glob("*.tmp"))


def test_write_failure_preserves_stdout_and_previous_reports(monkeypatch, tmp_path, capsys):
    first, second = exercise(rss(item(CDW + "a")), rss(item(FED)))

    async def fake_measure():
        return {"checked_at": NOW.isoformat(), "sources": {"cdw": first, "fed_bcreg": second}}

    def fail(*args):
        raise OSError("private details")

    monkeypatch.setattr(probe, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(probe, "measure", fake_measure)
    monkeypatch.setattr(probe.Path, "replace", fail)
    original = tmp_path / "previous.json"
    original.write_text("{}", encoding="utf-8")
    assert probe.main(["--live"]) == 2
    output = capsys.readouterr()
    assert json.loads(output.out)["sources"]["cdw"]["total"] == 1
    assert "Unable to save" in output.err and "private" not in output.err
    assert list(tmp_path.iterdir()) == [original] and original.read_text(encoding="utf-8") == "{}"
