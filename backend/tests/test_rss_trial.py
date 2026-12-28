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


def test_full_first_page_does_not_invent_a_gap_or_new_events():
    state = {}
    full = batch(*(row(n) for n in range(BATCH)))
    first = trial.evaluate(state, full, NOW)
    a = first["channels"]["curated"]
    assert a["full_page"] and a["baseline"] and not a["possible_gap"]
    assert a["added_ids"] is a["removed_ids"] is first["added_ids"] is None
    assert first["live_candidates"] == 0
    assert first["days_et"]["2026-12-28"]["gaps"] == 0
    for i in (1, 2):
        later = trial.evaluate(state, full, NOW + i * INTERVAL)
        channel = later["channels"]["curated"]
        assert channel["added_ids"] == channel["removed_ids"] == later["added_ids"] == 0
        assert channel["unchanged_ids_polls"] == i
        assert channel["latest_age_seconds"] == i * 300
    assert len(state["polls"]) == 3
    assert state["polls"][-1]["by_channel"]["curated"]["http"] == 200


def test_added_ids_are_not_new_events_and_may_move_between_queries():
    state = {}
    trial.evaluate(state, batch(STORY), NOW)
    noise = row(2, published=NOW + S, title="Will Apple approve a dividend?")
    shifted = trial.evaluate(state, batch(noise, watch=Page((STORY, noise), status=200)), NOW + INTERVAL)
    assert shifted["channels"]["watch"]["added_ids"] == 2
    assert shifted["channels"]["curated"]["removed_ids"] == 1
    assert shifted["added_ids"] == 1 and shifted["live_candidates"] == 0
    assert state["polls"][-1]["by_channel"]["curated"]["review"] == 1
    added = row(3, published=NOW + INTERVAL + S, title="Microsoft announces a dividend")
    changed = trial.evaluate(state, batch(added, watch=Page((added,), status=200)), NOW + 2 * INTERVAL)
    assert changed["added_ids"] == changed["live_candidates"] == 1
    assert changed["origins"] == {"live": 1}
    assert changed["channels"]["curated"]["unchanged_ids_polls"] == 0
    assert changed["channels"]["curated"]["latest_published"] == stamp(added.published)
    assert changed["channels"]["curated"]["latest_age_seconds"] == 299
    assert "new_ids=1" in trial._summary(changed)


def test_no_union_when_coverage_changes():
    state = {}
    trial.evaluate(state, batch(STORY), NOW)
    late = row(5, published=NOW + INTERVAL, title="Tesla declares dividend")
    partial = trial.evaluate(state, batch(STORY, watch=DOWN), NOW + INTERVAL)
    assert partial["added_ids"] is None
    recovered = trial.evaluate(state, batch(STORY, watch=Page((late,))), NOW + 2 * INTERVAL)
    assert recovered["added_ids"] is None and recovered["origins"] == {"recovery": 1}
    assert recovered["live_candidates"] == 0
    assert recovered["channels"]["watch"]["possible_gap"]
    assert trial.evaluate(state, batch(STORY, watch=Page((late,))), NOW + 3 * INTERVAL)["added_ids"] == 0


def test_legacy_state_can_resume_without_exposing_content(tmp_path):
    execute(tmp_path, [response(STORY), response()])
    path = tmp_path / "state.json"
    old = json.loads(path.read_text())
    old.pop("failures", None)
    for q in old["previous"].values():
        q.pop("unchanged", None)
    for key in ["added_ids", "unique_urls", "by_channel"]:
        old["polls"][0].pop(key, None)
    path.write_text(json.dumps(old))
    next_poll = execute(tmp_path, [response(STORY), response()], NOW + INTERVAL)
    assert next_poll["added_ids"] == 0 and next_poll["events"] == {"repeat": 1}
    assert "paper.com" not in path.read_text()
    assert "Apple" not in trial._summary(next_poll)


def test_network_outage_persists_wait_across_processes_then_clears(tmp_path):
    now = NOW
    for delay in (300, 600, 1200, 1800, 1800):
        out = execute(tmp_path, [httpx.ConnectError("hidden"), httpx.ReadTimeout("hidden")], now)
        assert out["retryable"] and out["status"] == "unmeasured"
        now += delay * S
        assert out["next_at"] == stamp(now)
        assert execute(tmp_path, [], now - S)["status"] == "wait"
    ok = execute(tmp_path, [response(STORY), response()], now)
    assert ok["next_at"] == stamp(now + INTERVAL)
    assert json.loads((tmp_path / "state.json").read_text())["failures"] == 0


def simulate_follow(folder, results, *, start=NOW, resume=False):
    clock = [start]
    calls = []
    waits = []

    def http(_):
        calls.append(clock[0])
        result = results[len(calls) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    async def sleep(seconds):
        assert 0 < seconds <= 3600
        waits.append(seconds)
        clock[0] += seconds * S
        assert len(waits) < 10

    rc = asyncio.run(
        trial.follow(
            folder,
            clock=lambda: clock[0],
            sleep=sleep,
            transport=httpx.MockTransport(http),
            database=None,
            resume=resume,
        )
    )
    assert rc == 2
    assert len(calls) == len(results)
    return waits, calls


def test_follow_retries_and_stops_on_denial(tmp_path, capsys):
    waits, calls = simulate_follow(
        tmp_path,
        [
            httpx.ConnectError("very private"),
            httpx.ConnectError("very private"),
            response(STORY),
            response(),
            httpx.Response(403),
        ],
    )
    assert waits == [300, 300] and calls[-1] == NOW + 2 * INTERVAL
    assert simulate_follow(tmp_path, [], start=NOW + H) == ([], [])
    out = capsys.readouterr().out
    assert "unmeasured" in out and "ok" in out and "denied" in out
    assert "very private" not in out and "Apple" not in out


@pytest.mark.parametrize("code", [429, 503])
def test_follow_obeys_retry_after_and_restart(tmp_path, code):
    execute(tmp_path, [response(), response()])
    waits, calls = simulate_follow(
        tmp_path,
        [
            httpx.Response(code, headers={"retry-after": "4500"}),
            response(STORY),
            response(),
            httpx.Response(401),
        ],
        start=NOW + S,
    )
    assert waits == [299, 3600, 900, 300]
    assert calls == [NOW + INTERVAL, NOW + 4800 * S, NOW + 4800 * S, NOW + 5100 * S]
    assert simulate_follow(tmp_path, [httpx.Response(403)], start=NOW + 5101 * S, resume=True)[0] == [
        299
    ]


def test_follow_stops_on_invalid_feed_and_rejects_concurrent_observers(tmp_path):
    invalid = httpx.Response(200, content=b"broken", headers={"content-type": "application/json"})
    assert simulate_follow(tmp_path, [invalid, invalid])[0] == []
    with FileLock(tmp_path / "follow.lock"), pytest.raises(Timeout):
        simulate_follow(tmp_path, [])


def test_follow_interruption_preserves_cooldown_and_releases_lock(tmp_path):
    async def interrupt(_):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            trial.follow(
                tmp_path,
                clock=lambda: NOW,
                sleep=interrupt,
                transport=httpx.MockTransport(lambda _: response()),
                database=None,
            )
        )
    with FileLock(tmp_path / "follow.lock", timeout=0):
        assert execute(tmp_path, [], NOW + S)["status"] == "wait"


@pytest.mark.parametrize("options", [["--follow"], ["--live", "--follow", "--cycles", "2"]])
def test_follow_requires_opt_in_and_no_mixed_mode(options):
    with pytest.raises(SystemExit) as result:
        trial.main(options)
    assert result.value.code == 2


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
