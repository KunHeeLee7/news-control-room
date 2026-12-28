"""Headless pipeline tests. Outbound calls are confined to mock transports."""

import json
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import test_pipeline
from fastapi.testclient import TestClient
from test_pipeline import CFG, JUDGE, LABEL, VECTOR, Stub, T, add, rows
from test_us_feeds import AT, URLS, Server, item, rss

from app import db as storage
from app import news_loop as loop
from app.main import create_app
from app.pipeline import card_source
from app.rngd import RngdError

db = test_pipeline.db
index = test_pipeline.index
CARD = dict(test_pipeline.CARD, title_ko="미국 반도체 수출 규정 변경")
LINKED = dict(
    JUDGE,
    link="regulation",
    candidate_numbers=[2],
    news_span="반도체 수출 규정",
    filing_span="Exports chip",
)


class NoFeeds:
    def submit(self, **kwargs):
        return {}


def metered(db, stub, cap=56, settings=CFG):
    return loop.Meter(settings, db, cap, httpx.MockTransport(stub.send))


def wall_clock(monkeypatch, start, **others):
    """Clocks that move only when the test moves them."""
    clock = {"wall": start} | others

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["wall"].astimezone(tz)

    monkeypatch.setattr(storage, "datetime", Clock)
    return clock


def tick(db, m, index=None, now=T, **kw):
    return loop.cycle(db, NoFeeds(), m, index, ("chip",), jobs=1, now=now, **kw)


def test_other_process_blocked_and_released(tmp_path):
    path = tmp_path / "example.db"
    script = """import sys
from app.news_loop import exclusive,Problem
try:
    with exclusive(sys.argv[1]):
        pass
except Problem as e:
    sys.exit(3 if str(e)=='worker_locked' else 4)
"""

    def enter():
        return subprocess.run(
            [sys.executable, "-c", script, str(path)],
            cwd=Path(__file__).resolve().parents[1],
            timeout=40,
            check=False,
        ).returncode

    with loop.exclusive(path):
        assert enter() == 3
        with loop.exclusive(tmp_path / "other.db"):
            pass
    assert enter() == 0


def test_new_feed_to_api_and_repoll(db, index):
    seen = []

    def send(req):
        seen.append(str(req.url))
        if str(req.url) == URLS["facts"]:
            return httpx.Response(200, content=rss("facts", item("facts", 1, "US export rule")))
        return httpx.Response(503)

    stub = Stub()
    stub.replies = [LABEL, CARD, VECTOR, LINKED]
    m = metered(db, stub)
    with loop.Collectors(db, transport=httpx.MockTransport(send), include_facts=True) as feeds:

        def once(at):
            return loop.cycle(db, feeds, m, index, ("chip",), jobs=2, now=at)

        first = once(AT)
        assert first["matches"] == {"indirect": 1} and first["calls"] == 4
        assert first["sources"]["facts"]["new"] == 1
        assert once(AT + timedelta(seconds=60))["calls"] == 0
        assert len(seen) == 5
        last = once(AT + timedelta(minutes=61))
        assert last["sources"]["facts"]["new"] == 0
        assert last["events"] == 1 and last["calls"] == 0 and len(seen) == 10
    with TestClient(create_app(db)) as api:
        assert len(api.get("/briefings?tickers=CHIP").json()["items"]) == 1
    assert rows(db, "select count(*) from event_versions") == [(1,)]


def test_low_budget_and_meter(db):
    add(db, "low")
    stub = Stub()
    stub.replies = [LABEL]
    m = metered(db, stub, cap=1)
    assert tick(db, m)["stop"] == "budget"
    assert rows(db, "select tries from articles") == [(0,)]
    m.generate_json("한국어", "입력")
    with pytest.raises(RngdError, match="run_budget"):
        m.generate_json("한국어", "입력")
    daily = metered(db, stub, settings=replace(CFG, daily_limit=1))
    assert tick(db, daily)["stop"] == "budget"
    assert len(stub.requests) == 1


def test_lease_and_interrupted_company_resume(db, index, monkeypatch):
    add(db, "crash")
    db.claim_next(T)
    stub = Stub()
    stub.replies = [LABEL, CARD, VECTOR, LINKED]
    m = metered(db, stub)
    assert tick(db, m, index)["calls"] == 0

    def interrupt(*_):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(loop.NewsWorker, "_analyze", interrupt)
        with pytest.raises(KeyboardInterrupt):
            tick(db, m, index, T + timedelta(minutes=6))
    assert rows(db, "select tries,state from articles") == [(2, "done")]
    assert len(m.ids) == 2
    result = tick(db, m, index, T + timedelta(minutes=7))
    assert result["resumed"]["companies"] == {"chip": "done"}
    assert result["calls"] == 2 and not result["processed"]
    assert tick(db, m, index, T + timedelta(minutes=8))["calls"] == 0
    assert rows(db, "select count(*) from event_versions") == [(1,)]


@pytest.mark.parametrize("version", ["news-card-v1", "news-card-v4"])
def test_pending_recovers_without_republishing(db, index, version):
    add(db, "later")
    stub = Stub()
    stub.replies = [LABEL, CARD, VECTOR, LINKED]
    m = metered(db, stub)
    assert tick(db, m)["matches"] == {"pending": 1}
    with db.transaction(True) as c:
        c.execute("update event_versions set prompt_version=?", (version,))
    assert tick(db, m, index)["matches"] == {"indirect": 1}
    assert len(m.ids) == 4


def test_search_failure_only_target_retried(db, index, monkeypatch):
    add(db, "failed")
    stub = Stub()
    stub.replies = [LABEL, CARD, VECTOR, VECTOR, LINKED]
    m = metered(db, stub)

    def broken(*a, **kw):
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(index, "search", broken)
        assert tick(db, m, index)["matches"] == {"failed": 1}
    assert tick(db, m, index)["calls"] == 0
    (target,) = loop.failed_targets(db)
    assert db.load_event(target.key[0])

    def retry():
        return loop.retry_failed(
            db,
            target,
            index=index,
            settings=CFG,
            match_version=loop.SERVICE_VERSION,
            transport=httpx.MockTransport(stub.send),
        )

    assert retry().state == "done"
    assert retry().state == "stale"
    assert len(stub.requests) == 5 and rows(db, "select count(*) from event_versions") == [(1,)]
    assert loop.status(db)["matches"] == {"indirect": 1}


def test_invalid_responses_stop_at_three(db):
    add(db, "broken")
    stub = Stub()
    stub.replies = [500] * 3
    m = metered(db, stub)
    for n in range(5):
        tick(db, m, now=T + timedelta(minutes=n))
    assert len(stub.requests) == 3 and rows(db, "select state,tries from articles") == [("failed", 3)]


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (401, "http_401"),
        (503, "http_503"),
        (httpx.ConnectError, "connection_error"),
        (httpx.ReadTimeout, "timeout"),
    ],
)
def test_outage_keeps_the_queue_and_the_allowance(db, failure, code):
    for name in ("one", "two", "three"):
        add(db, name)
    paths = []
    state = {"failure": failure}

    def send(request):
        paths.append(request.url.path.rpartition("/")[2])
        if isinstance(state["failure"], int):
            return httpx.Response(state["failure"])
        if state["failure"]:
            raise state["failure"]("away", request=request)
        if paths[-1] == "models":
            return httpx.Response(200, json={"data": [{"id": "gen"}, {"id": "emb"}]})
        content = json.dumps(dict(LABEL, us_economy=False))
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    m = loop.Meter(CFG, db, None, httpx.MockTransport(send))
    for minute in range(4):
        result = loop.cycle(db, NoFeeds(), m, None, ("chip",), jobs=3, now=T + timedelta(minutes=minute))
        assert result["stop"] == "offline" and result["model"] == {"trouble": code, "answered": None}
    # One try found the outage. After that only the free model list was requested.
    assert paths == ["completions", "models", "models", "models"] and len(m.ids) == 1
    assert rows(db, "select state,tries from articles order by tries") == [("pending", 0)] * 2 + [
        ("pending", 1)
    ]
    state["failure"] = None
    result = loop.cycle(db, NoFeeds(), m, None, ("chip",), jobs=3, now=T + timedelta(minutes=5))
    assert result["articles"] == {"excluded": 3} and result["stop"] == "batch"
    assert result["model"]["trouble"] is None and result["model"]["answered"]


def test_priority_and_fifo(db):
    name = rows(db, "select name_en from companies where company_id='chip'")[0][0]
    add(db, "older", when=T - timedelta(hours=2))
    add(db, "middle", body=name + " role", when=T - timedelta(hours=1))
    add(db, "newest")
    stub = Stub()
    stub.replies = [dict(LABEL, us_economy=False)] * 3
    m = metered(db, stub)
    assert [tick(db, m, offset=i)["processed"][0]["article_id"] for i in (0, 3, 4)] == [2, 1, 3]
    result = card_source(
        {"title": "intro", "body": "a" * 5200 + "Example Corp", "companies": ("Example",)}
    )
    assert "Example Corp" in result["excerpt"] and len(result["body"] + result["excerpt"]) <= 4000


def test_slow_origin_does_not_block_jobs(db):
    from concurrent.futures import Future

    slow = Future()

    class Feeds:
        @staticmethod
        def submit(**kw):
            return {"fed": slow}

    add(db, "available")
    stub = Stub()
    stub.replies = [dict(LABEL, us_economy=False)]
    result = loop.cycle(db, Feeds(), metered(db, stub), None, ("chip",), jobs=1, now=T, feed_timeout=0)
    assert result["sources"]["fed"]["status"] == "collecting" and not slow.done()
    assert result["articles"] == {"excluded": 1}


@pytest.mark.parametrize("cap", [56, None])
def test_service_cycles_do_not_require_open_browser(db, index, monkeypatch, tmp_path, cap):
    stub = Stub()
    stub.replies = [LABEL, CARD, VECTOR, LINKED]
    add(db, "service")
    m = metered(db, stub, cap=cap)
    assert m.snapshot()["run_remaining"] == cap
    calls = []

    def sync(*args):
        calls.append("sync")
        raise OSError("unavailable")

    def repair(idx, embed, *, budget):
        calls.append("repair")
        assert idx is index and budget == 20
        return {"status": "ready", "attempts": 0}

    monkeypatch.setattr(loop, "sync_sec", sync)
    monkeypatch.setattr(loop, "repair", repair)
    monkeypatch.setattr(loop, "available_index", lambda db: nullcontext(index))
    report = loop.run(
        db,
        m,
        ("chip",),
        rounds=2,
        jobs=1,
        interval=60,
        output=tmp_path / "worker.json",
        contact="test@example.org",
        sleep=calls.append,
        feeds_factory=lambda *a, **kw: nullcontext(NoFeeds()),
    )
    assert calls == ["sync", "repair", 60]
    first, second = report["cycles"]
    assert first["maintenance"]["sec_error"] == "OSError" and first["calls"] == 4
    assert second["matches"] == {"indirect": 1} and second["calls"] == 0
    output = (tmp_path / "worker.json").read_text()
    assert "test@example.org" not in output and CFG.api_key not in output


def test_command_line_ends_with_a_reason(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(loop, "LIVE", tmp_path / "news.sqlite3")
    assert loop.cli(["--service", "--sync", "--daily"]) == 2
    assert "Worker stopped prepare_annual_setup_first" in capsys.readouterr().out
    monkeypatch.setattr(loop, "main", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
    assert loop.cli([]) == 0
    monkeypatch.undo()
    with pytest.raises(SystemExit):
        loop.cli(["--live", "--daily"])


def test_quota_config_without_dimension(monkeypatch, tmp_path):
    from app import annual_setup, rngd

    monkeypatch.setattr(rngd, "ENV_FILE", tmp_path / "absent")
    monkeypatch.setattr(annual_setup, "ENV_FILE", tmp_path / "absent")
    monkeypatch.setattr(annual_setup, "LIVE", tmp_path / "ledger.db")
    for k in list(loop.os.environ):
        if k.startswith("RNGD_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("RNGD_API_KEY", CFG.api_key)
    monkeypatch.setenv("RNGD_DAILY_LIMIT", "0")
    monkeypatch.setenv("RNGD_QUOTA_SCOPE", "shared")
    monkeypatch.setenv("RNGD_RESET_UTC", "10:30")
    cfg = annual_setup.live_client().settings
    assert (cfg.daily_limit, cfg.quota_scope, cfg.reset_utc) == (0, "shared", "10:30")


def test_card_retry_uses_safe_specific_feedback(db, index):
    add(db, "policy")
    stub = Stub()
    stub.replies = [
        LABEL,
        dict(CARD, summary_ko="근거 없는 수치 9234명"),
        CARD,
        VECTOR,
        dict(LINKED, unknown_ko=None),
    ]
    result = tick(db, metered(db, stub), index)
    first, second = result["diagnostics"]
    assert first["code"] == "unsupported_number" and second["code"] == "invalid_unknown_ko"
    assert "9234" not in str(stub.requests[2]) and "unsupported_number" in str(stub.requests[2])
    assert result["events"] == 1 and result["matches"] == {"failed": 1}


def test_no_model_supplied_field_in_report(db):
    add(db, "policy")
    stub = Stub()
    stub.replies = [LABEL, dict(CARD, sensitiveField="untrusted"), CARD]
    result = tick(db, metered(db, stub))
    assert result["diagnostics"] == [{"article_id": 1, "stage": "card", "code": "invalid_schema"}]
    assert "sensitiveField" not in str(stub.requests[2])


def test_company_context_from_this_revision_only(db, index):
    from app.match_store import _mention

    name = rows(db, "select name_en from companies where company_id='chip'")[0][0]
    assert _mention("Pineapple", "Apple") is None
    assert _mention("Microsoft contact test@example.org", "Microsoft") is None
    assert _mention("Microsoft https://example.org", "Microsoft") is None
    assert _mention("before\nMicrosoft acted.\nafter", "Microsoft") == "Microsoft acted."
    sentence = name + " signed an export contract."
    add(db, "new contract", body="US trade. " * 500 + "\n" + sentence)
    stub = Stub()
    stub.replies = [LABEL, dict(CARD, key_value="ABC"), CARD, VECTOR, LINKED]
    result = tick(db, metered(db, stub), index)
    assert result["events"] == 1 and result["diagnostics"][0]["code"] == "invalid_key_value"
    assert "순수 한글" in str(stub.requests[2])
    prompt = stub.requests[-1]["messages"][-1]["content"]
    assert "official_context" in prompt and sentence in prompt and "US trade" not in prompt


def model_server(state, asked):
    """The free list always answers. A model answers unless its path is in the broken state."""

    def send(request):
        path = request.url.path.rpartition("/")[2]
        if path == "models":
            asked.append(path)
            return httpx.Response(200, json={"data": [{"id": "gen"}, {"id": "emb"}]})
        payload = json.loads(request.content)
        word = payload.get("max_tokens") == 1 or payload.get("input") == "1"
        asked.append(("word " if word else "article ") + path)
        if path == state.get("broken"):
            if isinstance(state["failure"], int):
                return httpx.Response(state["failure"])
            raise state["failure"]("away", request=request)
        if path == "embeddings":
            return httpx.Response(200, json={"data": [{"embedding": VECTOR}]})
        content = json.dumps(state["replies"].pop(0) if state["replies"] else JUDGE)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return httpx.MockTransport(send)


@pytest.mark.parametrize("failure", [503, 429, httpx.ReadTimeout])
def test_half_back_server_does_not_use_up_the_tries(db, failure):
    """An hour in which only the list answers once ended 20 of 25 waiting articles as failed."""
    for n in range(5):
        add(db, f"release {n}")
    asked = []
    state = {"broken": "completions", "failure": failure, "replies": []}
    m = loop.Meter(CFG, db, None, model_server(state, asked))

    def minute(n):
        return loop.cycle(db, NoFeeds(), m, None, ("chip",), jobs=5, now=T + timedelta(minutes=n))

    for n in range(60):
        assert minute(n)["stop"] == "offline"
    assert asked == ["article completions"] + ["models", "word completions"] * 59
    assert rows(db, "select state,tries,count(*) from articles group by 1,2") == [
        ("pending", 0, 4),
        ("pending", 1, 1),
    ]
    # One more word finds the server back, and the same round goes on with the articles.
    state |= {"broken": None, "replies": ["1"] + [dict(LABEL, us_economy=False)] * 5}
    assert minute(60)["articles"] == {"excluded": 5}


def test_lost_search_model_is_asked_before_the_next_article(db, index):
    add(db, "one")
    add(db, "two")
    asked = []
    state = {"broken": "embeddings", "failure": 503, "replies": [LABEL, CARD]}
    m = loop.Meter(CFG, db, None, model_server(state, asked))
    for n in range(3):
        result = loop.cycle(db, NoFeeds(), m, index, ("chip",), jobs=2, now=T + timedelta(minutes=n))
        assert result["stop"] == "offline" and result["articles"] == {"done": 1, "pending": 1}
    assert asked[-4:] == ["models", "word embeddings"] * 2
    assert asked.count("article embeddings") == 1
    state |= {"broken": None, "replies": [dict(LABEL, us_economy=False)]}
    result = loop.cycle(db, NoFeeds(), m, index, ("chip",), jobs=2, now=T + timedelta(minutes=3))
    assert result["articles"] == {"done": 1, "excluded": 1}


def sec_rounds(db, monkeypatch, tmp_path, answers, sleep=lambda _: None):
    """Run one round per answer with nothing to read or to analyse. Count the index checks."""
    repairs, meter = [], metered(db, Stub(), cap=None)
    model = SimpleNamespace(metadata={"model": CFG.embedding_model})
    index = SimpleNamespace(db=db, dimension=CFG.dimension, collection=model)
    monkeypatch.setattr(loop, "available_index", lambda _: nullcontext(index))
    monkeypatch.setattr(
        loop, "repair", lambda *a, **kw: repairs.append(1) or {"status": "ready", "attempts": 0}
    )
    left = [a for a in answers if a]
    monkeypatch.setattr(loop, "sync_sec", lambda *_: left.pop(0))
    report = loop.run(
        db,
        meter,
        ("chip",),
        rounds=len(answers),
        jobs=1,
        interval=60,
        output=tmp_path / "worker.json",
        contact="test@example.org",
        sleep=sleep,
        feeds_factory=lambda *a, **kw: nullcontext(NoFeeds()),
    )
    assert [c["maintenance"].get("sec") for c in report["cycles"]] == answers and not left
    return len(repairs)


def test_sec_is_asked_again_when_the_connection_returns(db, monkeypatch, tmp_path):
    lost, half = {"AAPL": "ConnectError"}, {"AAPL": "ok", "AMD": "ConnectTimeout"}
    # Once SEC is reachable, recheck locally in case the retry registered a new filing.
    assert sec_rounds(db, monkeypatch, tmp_path, [lost, half, {"AAPL": "ok"}, None, None]) == 2


def test_hours_asleep_count_toward_the_next_sec_check(db, monkeypatch, tmp_path):
    """A Mac's steady clock stands still during a sleep. The day in Seoul must not change here."""
    clock = wall_clock(monkeypatch, datetime(2026, 12, 28, tzinfo=UTC))
    naps = iter([5, 1, 5, -3])
    done = {"AAPL": "ok"}

    def sleep(_):
        clock["wall"] += timedelta(hours=next(naps))

    # Due after five and one hours, not after five more, and at once when the clock was set back.
    assert sec_rounds(db, monkeypatch, tmp_path, [done, None, done, None, None], sleep) == 2


@pytest.mark.parametrize("steady", [False, True])
def test_a_sleep_is_followed_by_a_full_round(db, monkeypatch, tmp_path, steady):
    """The wall clock jumps over a sleep. The steady clock may stand still, as it does on a Mac."""
    clock = wall_clock(monkeypatch, AT, steady=1000.0)

    def sleep(_):
        clock["wall"] += timedelta(minutes=75)
        clock["steady"] += 75 * 60 if steady else 0

    monkeypatch.setattr(loop, "time", SimpleNamespace(monotonic=lambda: clock["steady"]))
    monkeypatch.setattr(loop, "available_index", lambda _: nullcontext(None))
    add(db, "interrupted")
    assert db.claim_next()["tries"] == 1
    server = Server()
    read = []

    def handle(request):
        read.append(str(request.url))
        return server.handle(request)

    stub = Stub()
    stub.replies = [dict(LABEL, us_economy=False)] * 11
    report = loop.run(
        db,
        metered(db, stub, cap=None),
        ("chip",),
        rounds=2,
        jobs=50,
        interval=60,
        output=tmp_path / "worker.json",
        sleep=lambda s: (sleep(s), setattr(server, "round", 1)),
        feeds_factory=lambda db, **kw: loop.Collectors(
            db, transport=httpx.MockTransport(handle), pause=lambda _: None, **kw
        ),
    )
    before, after = report["cycles"]
    assert before["articles"] == {"excluded": 5, "processing": 1}
    assert {v["new"] for v in after["sources"].values()} == {1} and len(after["sources"]) == 5
    assert after["articles"] == {"excluded": 11} and all(read.count(u) == 2 for u in URLS.values())
    assert rows(db, "select tries,count(*) from articles group by 1") == [(1, 10), (2, 1)]


@pytest.mark.parametrize("failure", ["sec_error", "partial", "index", "both"])
def test_filing_history_and_recovery(db, tmp_path, monkeypatch, failure):
    """Poll the actual report, including 101 idle cycles and an independent restart."""
    from app import sec_annual, service_status

    clock = wall_clock(monkeypatch, datetime(2026, 12, 28, tzinfo=UTC))
    all_ok = dict.fromkeys(sec_annual.COMPANIES, "ok")
    full = [{"company": key.lower(), "state": "ready"} for key in all_ok]
    # Two filings for one issuer must not compensate for an absent or broken issuer.
    partial = full[:-1] + [full[0]]
    readings = {}
    output = tmp_path / "worker.json"
    worker = SimpleNamespace(alive=lambda: True, began=storage.stamp(), started=0, log="", why="")
    monkeypatch.setattr(service_status, "LIVE", output)
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", ""))
    index = SimpleNamespace(
        db=db,
        dimension=CFG.dimension,
        collection=SimpleNamespace(metadata={"model": CFG.embedding_model}),
    )
    monkeypatch.setattr(loop, "available_index", lambda _: nullcontext(index))
    attempts = []

    def sync(*args):
        attempts.append(storage.stamp())
        if len(attempts) == 1:
            if failure == "sec_error":
                raise OSError("offline")
            if failure in ("partial", "both"):
                return {"AAPL": "ok"}
        return all_ok

    def check(*args, **kwargs):
        rows = partial if failure in ("index", "both") and len(attempts) == 1 else full
        return {"status": "ready", "attempts": 0, "rows": rows}

    monkeypatch.setattr(loop, "sync_sec", sync)
    monkeypatch.setattr(loop, "repair", check)

    def sleep(_):
        n = len(readings) + 1
        readings[n] = service_status.look(db, worker, 10, "")["공시"]
        clock["wall"] += timedelta(hours=6) if n == 102 else timedelta(minutes=1)

    report = loop.run(
        db,
        metered(db, Stub(), cap=None),
        ("chip",),
        rounds=103,
        jobs=1,
        interval=60,
        output=output,
        contact="test@example.org",
        sleep=sleep,
        feeds_factory=lambda *a, **kw: nullcontext(NoFeeds()),
    )
    assert len(attempts) == 2 and len(report["cycles"]) == 100
    assert all(not c["maintenance"] for c in report["cycles"][:-1])
    for n in (1, 100, 101, 102):
        assert readings[n] == readings[1]
        assert readings[n][0] == ("부분" if failure in ("index", "both") else "확인 못 함")
        if failure in ("index", "both"):
            assert "9/10" in readings[n][1]
        if failure in ("partial", "both"):
            assert "1/10" in readings[n][1]
    assert report["filing_checks"]["sec"]["at"] == attempts[-1]
    assert service_status.look(db, worker, 9, "")["공시"][0] == "정상"
    worker.began = storage.stamp(storage.time_of() + timedelta(seconds=1))
    assert "공시" not in service_status.look(db, worker, 10, "")
    sec_annual.record(
        output, {"start": worker.began, "cycles": [report["cycles"][-1] | {"maintenance": {}}]}
    )
    assert service_status.look(db, worker, 10, "")["공시"][0] == "미확인"


def test_reopen_rechecks_index_without_hiding_sec_failure(db, tmp_path, monkeypatch):
    from app import sec_annual, service_status

    clock = wall_clock(monkeypatch, datetime(2026, 12, 28, tzinfo=UTC))
    output = tmp_path / "worker.json"
    worker = SimpleNamespace(alive=lambda: True, began=storage.stamp(), started=0, log="", why="")
    monkeypatch.setattr(service_status, "LIVE", output)
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", ""))
    index = SimpleNamespace(
        db=db,
        dimension=CFG.dimension,
        collection=SimpleNamespace(metadata={"model": CFG.embedding_model}),
    )
    openings = iter([None, index, index])
    monkeypatch.setattr(loop, "available_index", lambda _: nullcontext(next(openings)))
    sec_calls = []
    monkeypatch.setattr(loop, "sync_sec", lambda *_: sec_calls.append(1) or {"AAPL": "http_503"})
    checks = []

    def local(idx, embed, *, budget):
        assert idx is index and embed is None and budget == 0
        checks.append(1)
        rows = [{"company": k.lower(), "state": "ready"} for k in sec_annual.COMPANIES]
        return {"status": "ready", "attempts": 0, "rows": rows}

    monkeypatch.setattr(loop, "repair", local)
    states = []

    def next_round(_):
        states.append(service_status.look(db, worker, 10, "")["공시"][0])
        clock["wall"] += timedelta(minutes=1)

    result = loop.run(
        db,
        metered(db, Stub(), cap=None),
        ("chip",),
        rounds=3,
        jobs=1,
        interval=60,
        output=output,
        contact="test@example.org",
        sleep=next_round,
        feeds_factory=lambda *a, **kw: nullcontext(NoFeeds()),
    )
    assert states == ["부분", "확인 못 함"]
    assert service_status.look(db, worker, 10, "")["공시"][0] == "확인 못 함"
    last = result["filing_checks"]
    assert last["sec"]["at"] < last["index"]["at"]
    assert sec_calls == checks == [1] and not result["requests"]
