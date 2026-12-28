import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from filelock import FileLock, Timeout

from app import rss_trial as trial
from app.db import stamp
from app.rss_tick import BATCH, INTERVAL, Page, Story

NOW = datetime(2026, 12, 28, 14, 30, tzinfo=UTC)
S = timedelta(seconds=1)
H = timedelta(hours=1)
STORY = Story("1", NOW, "paper.com", "Apple approves $5 billion buyback", "https://paper.com/a")
EMPTY = Page(status=200)
DOWN = Page(error="network")


def row(n, **kw):
    return replace(STORY, id=str(n), url=f"https://paper.com/{n}", **kw)


def batch(*stories, watch=EMPTY):
    return {"curated": Page(stories, status=200), "watch": watch}


def response(*stories):
    return httpx.Response(
        200,
        json={
            "stories": [
                {
                    "id": s.id,
                    "site": s.site,
                    "title": s.title,
                    "url": s.url,
                    "time": int(s.published.timestamp() * 1000),
                    "description": "private text",
                }
                for s in stories
            ]
        },
    )


def execute(folder, replies, at=NOW, **extra):
    seen = []

    def http(request):
        seen.append(request.url.host)
        reply = replies[len(seen) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    report = asyncio.run(
        trial.once(folder, clock=lambda: at, transport=httpx.MockTransport(http), **extra)
    )
    assert seen == ["api.tickertick.com"] * len(replies)
    return report


@pytest.mark.parametrize(
    "args", [[], ["--l"], ["--cycles", "2"], ["--live", "--cycles", "0"], ["--live", "--cycles", "289"]]
)
def test_explicit_bounded_runs_only(args):
    with pytest.raises(SystemExit) as exit_status:
        trial.main(args)
    assert exit_status.value.code == 2


def test_limited_storage_and_repeated_observations_after_restart(tmp_path, capsys):
    def tick(at):
        return execute(tmp_path, [response(STORY), response(STORY)], at, database=None)

    a = tick(NOW)
    assert a["channels"]["curated"]["additional_urls"] == a["unique_urls"] == 1
    assert a["channels"]["watch"]["additional_urls"] == 0
    assert a["events"] == {"new": 1, "repeat": 1}
    assert a["origins"] == {"initial": 1}
    assert a["display_eligible"] == 0 and a["actual_displayed"] is None
    assert execute(tmp_path, [], NOW + INTERVAL - S)["status"] == "wait"
    for i in (1, 2):
        b = tick(NOW + i * INTERVAL)
        assert b["events"] == {"repeat": 2}
        assert b["origins"] == {} and b["candidates_new"] == 0
    day = b["days_et"]["2026-12-28"]
    assert day["measured_polls"] == 3
    assert day["observed"]["day"]["first_seen"] == 1
    assert day["observed"]["day"]["live_received"] == 0
    assert json.loads((tmp_path / "latest.json").read_text()) == b
    text = (tmp_path / "state.json").read_text() + str(b) + capsys.readouterr().out
    for field in ("Apple", "paper.com", "AAPL", "buyback", "private text", "https://"):
        assert field not in text


def test_mixed_inputs_gap_and_late():
    state = {}
    trial.evaluate(state, batch(STORY), NOW)
    result = trial.evaluate(
        state,
        batch(
            STORY,
            row(2, title="Tesla approves $5 billion buyback", published=NOW + S),
            row(3, title="Nvidia approves $5 billion buyback", published=NOW - S),
            row(4, title="Apple approves $6 billion buyback"),
            row(5, title="Apple approves $5 billion buyback"),
            row(6, title="Apple approves $5 billion buyback", published=NOW - 51 * H),
            row(7, title="Apple's new product?"),
            row(8, title="US agencies sign new contract", published=NOW + H),
        ),
        NOW + INTERVAL,
        filings=(),
    )
    assert result["origins"] == {"backfill": 1, "live": 1}
    assert result["events"] == {"new": 2, "repeat": 1, "possible_followup": 1, "same_title": 1}
    assert result["filing_matches"] == {"none": 2}
    assert result["channels"]["curated"]["selection"] == {
        "candidate": 5,
        "outside_window": 2,
        "review": 1,
    }
    later = trial.evaluate(
        state, batch(row(9, title="Microsoft approves $8 billion buyback", published=NOW + H)), NOW + H
    )
    assert later["origins"] == {"recovery": 1}
    assert later["channels"]["curated"]["possible_gap"]


def test_missing_or_empty_are_distinct_and_partial_recovers():
    state = {}
    result = trial.evaluate(state, {"curated": DOWN, "watch": DOWN}, NOW)
    assert result["unique_urls"] is result["candidates_new"] is result["display_eligible"] is None
    assert result["days_et"]["2026-12-28"]["observed"] is None
    assert result["status"] == "unmeasured"
    partial = trial.evaluate(state, batch(watch=DOWN), NOW + INTERVAL)
    assert partial["status"] == "partial" and partial["candidates_new"] == 0
    assert partial["channels"]["watch"]["valid"] is None
    assert partial["channels"]["curated"]["valid"] == 0
    assert partial["days_et"]["2026-12-28"]["observed"]["day"]["first_seen"] == 0
    report = trial.evaluate(state, batch(watch=Page((STORY,), status=200)), NOW + INTERVAL * 2)
    assert report["origins"] == {"initial": 1}
    slots = report["days_et"]["2026-12-28"]["observed"]["windows"]
    assert slots["09:30-10:30"]["live_received"] == 0
    assert slots["10:30-11:30"]["live_received"] is None
    assert slots["10:30-11:30"]["published"] is None


@pytest.mark.parametrize("title", ["Apple approves $6 billion buyback", "Should I buy Apple?"])
def test_cross_query_conflict_is_not_an_event(title):
    other = replace(STORY, title=title)
    for first, second in ((STORY, other), (other, STORY)):
        report = trial.evaluate({}, batch(first, watch=Page((second,), status=200)), NOW)
        assert report["events"]["conflict_review"] >= 1
        assert report["candidates_new"] == 0


def test_disputed_page_rejects_both_versions_and_later_repetitions(tmp_path):
    report = execute(
        tmp_path,
        [response(STORY, replace(STORY, title="Apple approves $9 billion buyback"), STORY), response()],
    )
    assert report["channels"]["curated"]["rejected"] == {"conflict": 3}
    assert report["status"] == "partial" and report["candidates_new"] == 0


@pytest.mark.parametrize(
    "invalid",
    [{"version": 1}, {"version": 1, "next_at": ""}, {"version": 1, "next_at": stamp(NOW), "marks": 1}],
)
def test_bad_state_header_stops_before_poll(tmp_path, invalid):
    (tmp_path / "state.json").write_text(json.dumps(invalid))
    with pytest.raises(ValueError):
        execute(tmp_path, [])


def test_saturation_and_cleanup():
    state = {}
    trial.evaluate(state, batch(row(900)), NOW)
    page = batch(*(row(n, published=NOW + S) for n in range(BATCH)))
    report = trial.evaluate(state, page, NOW + INTERVAL)
    assert report["channels"]["curated"]["possible_gap"]
    assert report["channels"]["curated"]["full_page"]
    assert report["channels"]["curated"]["overlap"] == 0
    assert trial.evaluate(state, page, NOW + 2 * INTERVAL)["channels"]["curated"]["overlap"] == BATCH
    trial.evaluate(state, batch(), NOW + 54 * H)
    assert state["marks"] == state["records"] == []
    assert len(state["polls"]) == 1


@pytest.mark.parametrize("start", [NOW, datetime(2026, 7, 1, 13, 30, tzinfo=UTC)])
def test_ny_open_dst_and_exclusive_close(start):
    records = [
        {"published": stamp(t), "seen": stamp(t), "origin": "live"}
        for t in [
            start - S,
            start,
            start + H - S,
            start + H,
            start + 6 * H,
            start + 6.5 * H - S,
            start + 6.5 * H,
        ]
    ]
    view = trial.day_counts(records, start.date())
    assert view["day"]["published"] == 7
    assert [w["live_received"] for w in view["windows"].values()] == [2, 1, 0, 0, 0, 0, 2]
    assert [w["target"] for w in view["windows"].values()] == [10] * 6 + [5]


def test_midnight_and_later_discovery():
    midnight = datetime(2026, 12, 29, 5, tzinfo=UTC)
    state = {}
    trial.evaluate(state, batch(), midnight - S)
    days = trial.evaluate(state, batch(replace(STORY, published=midnight - S)), midnight)["days_et"]
    d1, d2 = [days[key]["observed"]["day"] for key in ["2026-12-28", "2026-12-29"]]
    assert d1["published"] == d2["first_seen"] == 1
    assert d1["first_seen"] == d2["published"] == 0
    assert d2["live_received"] == 0


def test_synthetic_100_cannot_pass_rights_or_service_checks():
    minute = timedelta(minutes=1)
    state = {}
    trial.evaluate(state, batch(), NOW - INTERVAL)
    for n in range(100):
        when = NOW + minute * 4 * n
        article = row(n, published=when, title=f"US company {n} reports quarterly earnings results")
        report = trial.evaluate(state, batch(article), when)
    view = report["days_et"]["2026-12-28"]["observed"]
    assert view["day"]["published"] == view["day"]["live_received"] == 100
    assert [w["live_received"] for w in view["windows"].values()] == [15] * 6 + [8]
    assert view["day"]["display_eligible"] == 0
    assert report["target_status"] == "unverified"


@pytest.mark.parametrize("status", [401, 403])
def test_denied_stops_both_queries_across_sessions(tmp_path, status):
    assert execute(tmp_path, [httpx.Response(status)])["blocked"]
    assert execute(tmp_path, [], NOW + H)["status"] == "denied"
    assert execute(tmp_path, [], NOW + S, resume=True)["status"] == "wait"
    assert execute(tmp_path, [response(), response()], NOW + H, resume=True)["status"] == "ok"


@pytest.mark.parametrize("status", [429, 503])
def test_retry_after_respected_across_runs(tmp_path, status):
    report = execute(tmp_path, [response(STORY), httpx.Response(status, headers={"retry-after": "900"})])
    assert report["status"] == "partial"
    assert execute(tmp_path, [], NOW + INTERVAL, resume=True)["status"] == "wait"
    assert execute(tmp_path, [response(), response()], NOW + 3 * INTERVAL)["status"] == "ok"


def test_bad_existing_database_never_overwritten(tmp_path):
    db = tmp_path / "existing.db"
    db.write_bytes(b"bad")
    report = execute(tmp_path, [response(STORY), response()], database=db)
    assert report["filing_source"] == "unavailable" and report["candidates_new"] == 1
    assert db.read_bytes() == b"bad"


def test_lock_and_corrupt_state_before_any_request(tmp_path):
    with FileLock(tmp_path / "trial.lock"), pytest.raises(Timeout):
        execute(tmp_path, [])
    path = tmp_path / "state.json"
    path.write_text("{")
    with pytest.raises(ValueError):
        execute(tmp_path, [])
    assert path.read_text() == "{"


def test_crash_does_not_cause_immediate_retry(tmp_path):
    with pytest.raises(IndexError):
        execute(tmp_path, [])
    assert execute(tmp_path, [], NOW + S)["status"] == "wait"


def test_failed_write_leaves_previous_state(tmp_path):
    file = tmp_path / "state.json"
    file.write_text("old")
    with pytest.raises(TypeError):
        trial._save(file, {"invalid": object()})
    assert list(tmp_path.iterdir()) == [file]
    assert file.read_text() == "old"


@pytest.mark.parametrize("status,exit_code,expected", [("ok", 0, 6), ("error", 2, 2), ("deny", 2, 1)])
def test_three_cycles_or_no_futile_retries(tmp_path, status, exit_code, expected, capsys):
    clock = [NOW]
    calls = []

    async def sleep(t):
        assert t == 300
        clock[0] += timedelta(seconds=t)

    def http(_):
        calls.append(clock[0])
        if status == "error":
            raise httpx.ConnectError("private")
        if status == "deny":
            return httpx.Response(403)
        return response(STORY)

    result = asyncio.run(
        trial.run(
            3,
            folder=tmp_path,
            clock=lambda: clock[0],
            sleep=sleep,
            transport=httpx.MockTransport(http),
            database=None,
        )
    )
    assert result == exit_code and len(calls) == expected
    log = capsys.readouterr().out
    assert "private" not in log and "Apple" not in log
    if status == "ok":
        assert calls[4] == NOW + 2 * INTERVAL
        assert json.loads(log.splitlines()[-1])["events"] == {"repeat": 2}
