import json
import logging
import sqlite3
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event

import httpx
import pytest

from app import db as storage
from app import rngd
from app.rngd import RngdClient, RngdError, RngdSettings

KEY = "dummy-private-test-value"
SAMPLE = {
    "RNGD_BASE_URL": "https://rngd.test/v1/",
    "RNGD_API_KEY": KEY,
    "RNGD_MODEL": "generation",
    "RNGD_EMBEDDING_MODEL": "embedding",
    "RNGD_EMBEDDING_DIM": "3",
    "RNGD_TIMEOUT_SECONDS": "7.5",
    "RNGD_DAILY_LIMIT": "5000",
    "RNGD_QUOTA_SCOPE": "test-team",
    "RNGD_RESET_UTC": "15:00",
    "RNGD_MAX_RETRIES": "0",
}


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(rngd, "ENV_FILE", path)
    for name in SAMPLE:
        monkeypatch.delenv(name, raising=False)
    path.write_text("".join(f"{k}={v}\n" for k, v in SAMPLE.items()), encoding="utf-8")
    return path


@pytest.fixture
def db(tmp_path):
    return storage.Database(tmp_path / "calls.sqlite3")


def mock_client(db, handler, **overrides):
    settings = replace(RngdSettings.load(), **overrides)
    return RngdClient(settings, db=db, transport=httpx.MockTransport(handler))


def calls(db):
    with db.transaction() as c:
        return [dict(row) for row in c.execute("SELECT * FROM model_calls ORDER BY id")]


def test_separate_requests(db, monkeypatch, caplog):
    monkeypatch.setenv("RNGD_MODEL", "server-override")
    caplog.set_level(logging.DEBUG)
    paths = []

    def handle(request):
        assert request.method == "POST"
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert request.extensions["timeout"]["read"] == 7.5
        assert KEY.encode() not in request.content
        paths.append(request.url.path)
        if request.url.path == "/v1/chat/completions":
            assert json.loads(request.content) == {
                "model": "server-override",
                "messages": [{"role": "user", "content": "요약"}],
            }
            return httpx.Response(200, json={"choices": [{"message": {"content": "결과"}}]})
        assert json.loads(request.content) == {"model": "embedding", "input": "공시"}
        return httpx.Response(200, json={"data": [{"embedding": [1, -2.5, 0]}]})

    client = mock_client(db, handle)
    assert client.generate("요약") == "결과"
    assert client.embed("공시") == [1.0, -2.5, 0.0]
    assert paths == ["/v1/chat/completions", "/v1/embeddings"]
    assert KEY not in repr(client.settings) + caplog.text


def test_no_dotenv_or_key(config, monkeypatch):
    config.unlink()
    for name in SAMPLE.keys() - {"RNGD_API_KEY"}:
        monkeypatch.setenv(name, SAMPLE[name])
    with pytest.raises(RngdError, match="missing_RNGD_API_KEY"):
        RngdSettings.load()


@pytest.mark.parametrize(
    "name,value",
    [
        ("RNGD_API_KEY", "  "),
        ("RNGD_API_KEY", "bad\nkey"),
        ("RNGD_MODEL", ""),
        ("RNGD_EMBEDDING_MODEL", ""),
        ("RNGD_BASE_URL", "http://rngd.test/v1"),
        ("RNGD_BASE_URL", "https://user:pass@rngd.test/v1"),
        ("RNGD_BASE_URL", "https://rngd.test/v1?key=bad"),
        ("RNGD_EMBEDDING_DIM", "0"),
        ("RNGD_EMBEDDING_DIM", "three"),
        ("RNGD_TIMEOUT_SECONDS", "nan"),
        ("RNGD_TIMEOUT_SECONDS", "-2"),
    ],
)
def test_invalid_config(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(RngdError):
        RngdSettings.load()


@pytest.mark.parametrize(
    "failure,expected",
    [
        (httpx.ReadTimeout, "timeout"),
        (httpx.ConnectError, "connection_error"),
        (302, "http_error"),
        (401, "http_error"),
        (429, "http_error"),
        (503, "http_error"),
        (200, "invalid_json"),
    ],
)
def test_failure_is_safe_and_single_attempt(db, failure, expected, caplog):
    calls = []
    caplog.set_level(logging.DEBUG)

    def handle(request):
        calls.append(request.url.path)
        if isinstance(failure, type):
            raise failure(KEY, request=request)
        return httpx.Response(failure, headers={"Location": "https://other.test/"}, text=KEY)

    with pytest.raises(RngdError) as exc:
        mock_client(db, handle).generate("x")
    assert exc.value.code == expected
    assert exc.value.status == (failure if expected == "http_error" else None)
    assert calls == ["/v1/chat/completions"]
    assert KEY not in caplog.text + "".join(traceback.format_exception(exc.value))


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"choices": []},
        {"choices": [None]},
        {"choices": [{"message": {"content": " "}}]},
        {"choices": [{"message": {"content": KEY}}]},
    ],
)
def test_reject_invalid_generation(db, payload):
    with pytest.raises(RngdError) as exc:
        mock_client(db, lambda _: httpx.Response(200, json=payload)).generate("test")
    assert KEY not in str(exc.value)


@pytest.mark.parametrize(
    "raw,code",
    [
        ("[1,2]", "wrong_dimension"),
        ("[1,2,3,4]", "wrong_dimension"),
        ("[1,true,3]", "invalid_embedding"),
        ('[1,"2",3]', "invalid_embedding"),
        ("[1,1e500,3]", "invalid_embedding"),
        ("[NaN,2,3]", "invalid_embedding"),
        ("null", "invalid_embedding"),
        ("[" + "9" * 400 + ",1,2]", "invalid_embedding"),
    ],
)
def test_embedding_validation(db, raw, code):
    body = '{"data":[{"embedding":' + raw + "}]}"
    with pytest.raises(RngdError, match=code):
        mock_client(db, lambda _: httpx.Response(200, text=body)).embed("x")


@pytest.mark.parametrize("operation", ["embed", "generate"])
def test_empty_input_does_not_send(db, operation):
    client = mock_client(db, lambda _: pytest.fail("unexpected request"))
    with pytest.raises(RngdError, match="empty_input"):
        getattr(client, operation)(" ")


@pytest.mark.parametrize(
    "args,rows,status",
    [
        ([], [], 0),
        (["--models"], [{"id": "generation"}, {"id": "embedding"}], 0),
        (["--models"], [{"id": "embedding"}], 1),
        (["--models"], [KEY], 1),
    ],
)
def test_cli(monkeypatch, capsys, args, rows, status):
    requests = []

    def handle(client, request, **kwargs):
        requests.append((request.method, request.url.path))
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        return httpx.Response(200, json={"data": rows})

    monkeypatch.setattr(httpx.Client, "send", handle)
    monkeypatch.setattr(sys, "argv", ["rngd", *args])
    assert rngd.main() == status
    assert requests == ([("GET", "/v1/models")] if args else [])
    assert KEY not in capsys.readouterr().out


@pytest.mark.parametrize("operation", ["embed", "generate"])
def test_never_send_key_in_input(db, operation):
    client = mock_client(db, lambda _: pytest.fail("unexpected request"))
    with pytest.raises(RngdError, match="unsafe_input"):
        getattr(client, operation)(f"secret: {KEY}")


def test_never_send_key_in_url(monkeypatch):
    monkeypatch.setenv("RNGD_BASE_URL", f"https://rngd.test/{KEY}")
    with pytest.raises(RngdError, match="unsafe_config"):
        RngdSettings.load()


def test_cli_no_configuration(config, monkeypatch, capsys):
    config.unlink()
    monkeypatch.setattr(sys, "argv", ["rngd", "--models"])
    assert rngd.main() == 1
    assert "missing_RNGD_EMBEDDING_DIM" in capsys.readouterr().out


def test_broken_config_file(config):
    config.write_bytes(bytes([255]))
    with pytest.raises(RngdError, match="unreadable_config"):
        RngdSettings.load()


def test_waiting_for_key_checks_other_settings_first(config, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rngd"])
    monkeypatch.setenv("RNGD_API_KEY", "")
    monkeypatch.setenv("RNGD_EMBEDDING_DIM", "0")
    assert rngd.main() == 1
    assert "invalid_number" in capsys.readouterr().out
    monkeypatch.delenv("RNGD_EMBEDDING_DIM")
    assert rngd.main() == 1
    assert "키 입력 대기" in capsys.readouterr().out


def test_key_rotation_with_new_https_endpoint(config, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rngd", "--models"])
    requests = []

    def handle(client, request, **kwargs):
        requests.append(request.url)
        if request.headers["Authorization"] == f"Bearer {KEY}":
            return httpx.Response(401, text=KEY)
        assert request.headers["Authorization"] == "Bearer renewed-test-secret"
        return httpx.Response(200, json={"data": [{"id": "generation"}, {"id": "embedding"}]})

    monkeypatch.setattr(httpx.Client, "send", handle)
    assert rngd.main() == 1
    assert "401" in capsys.readouterr().out
    config.write_text(
        config.read_text(encoding="utf-8")
        .replace(KEY, "renewed-test-secret")
        .replace("rngd.test", "next.test:8443/api"),
        encoding="utf-8-sig",
    )
    assert rngd.main() == 0
    assert requests == [
        httpx.URL("https://rngd.test/v1/models"),
        httpx.URL("https://next.test:8443/api/v1/models"),
    ]
    assert "renewed-test-secret" not in capsys.readouterr().out


def test_environment_key_wins_over_file(config, monkeypatch):
    monkeypatch.setenv("RNGD_API_KEY", "session-test-secret")
    assert RngdSettings.load().api_key == "session-test-secret"
    monkeypatch.delenv("RNGD_API_KEY")
    assert RngdSettings.load().api_key == KEY


def success(request):
    if request.url.path.endswith("/embeddings"):
        return httpx.Response(200, json={"data": [{"embedding": [0, 1, 2]}]})
    return httpx.Response(200, json={"choices": [{"message": {"content": "done"}}]})


def test_one_slot_shared_by_two_workers(db):
    other = storage.Database(db.path)
    start = Barrier(2, timeout=8)
    refused = Event()
    sent = []

    def handle(request):
        sent.append(request.url.path)
        # 응답이 오기 전에도 다른 작업자는 예약을 확인하고 즉시 중단해야 한다.
        assert refused.wait(8)
        return success(request)

    def run(call):
        start.wait()
        try:
            call("example")
        except RngdError as exc:
            assert exc.code == "quota_exhausted"
            refused.set()
            return "blocked"
        return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(10):
            sent.clear()
            refused.clear()
            clients = [
                mock_client(d, handle, daily_limit=1, quota_scope=f"race-{i}") for d in (db, other)
            ]
            assert sorted(pool.map(run, [clients[0].generate, clients[1].embed])) == ["blocked", "ok"]
            assert len(sent) == 1
    rows = calls(db)
    assert len(rows) == len({r["request_id"] for r in rows}) == 10
    assert all(r["outcome"] == "ok" and r["elapsed_ms"] >= 0 for r in rows)


def test_retry_has_own_reservation_and_latency(db, monkeypatch):
    clock = iter([10, 10.125, 11, 11.250, 13, 13.375])
    monkeypatch.setattr(rngd, "monotonic", lambda: next(clock))
    delays = []

    def pause(seconds):
        assert calls(db)[-1]["outcome"] in ("timeout", "error")
        delays.append(seconds)

    monkeypatch.setattr(rngd, "sleep", pause)

    def handle(request):
        rows = calls(db)
        assert rows[-1]["outcome"] == "started"
        if len(rows) == 1:
            raise httpx.ReadTimeout(KEY)
        if len(rows) == 2:
            return httpx.Response(503, text=KEY)
        return success(request)

    client = mock_client(db, handle, max_retries=2, daily_limit=3)
    assert client.embed("private prompt") == [0, 1, 2]
    assert delays == [0.5, 1.0]
    with pytest.raises(RngdError, match="quota_exhausted"):
        client.generate("x")
    rows = calls(db)
    assert [(r["task"], r["outcome"], r["error_code"], r["elapsed_ms"]) for r in rows] == [
        ("embed", "timeout", "timeout", 125),
        ("embed.retry1", "error", "http_503", 250),
        ("embed.retry2", "ok", None, 375),
    ]
    assert len({r["request_id"] for r in rows}) == 3
    assert all(r["model"] == "embedding" and r["quota_scope"] == "test-team" for r in rows)
    assert KEY not in str(rows) and "private prompt" not in str(rows)


def test_other_call_can_take_last_slot_during_backoff(db, monkeypatch):
    def use_slot(_):
        assert mock_client(db, success, daily_limit=2).embed("other") == [0, 1, 2]

    monkeypatch.setattr(rngd, "sleep", use_slot)
    client = mock_client(db, lambda _: httpx.Response(502), daily_limit=2, max_retries=1)
    with pytest.raises(RngdError, match="quota_exhausted"):
        client.generate("x")
    assert [(r["task"], r["outcome"]) for r in calls(db)] == [("generate", "error"), ("embed", "ok")]


@pytest.mark.parametrize("status", [401, 403, 429, 400, 302, 200])
def test_no_retry_for_permanent_or_invalid_response(db, status, monkeypatch):
    monkeypatch.setattr(rngd, "sleep", lambda _: pytest.fail("unexpected retry"))
    client = mock_client(db, lambda _: httpx.Response(status, text=KEY), max_retries=3)
    with pytest.raises(RngdError):
        client.generate("x")
    (row,) = calls(db)
    assert row["outcome"] == "error"
    assert row["error_code"] == ("invalid_json" if status == 200 else f"http_{status}")


def test_bad_dimension_counts_as_failure(db):
    client = mock_client(db, success, max_retries=2, dimension=1)
    with pytest.raises(RngdError, match="wrong_dimension"):
        client.embed("x")
    (row,) = calls(db)
    assert (row["outcome"], row["error_code"]) == ("error", "wrong_dimension")


def test_retry_limit_preserves_last_failure(db, monkeypatch):
    monkeypatch.setattr(rngd, "sleep", lambda _: None)

    def fail(_):
        raise httpx.ConnectError(KEY)

    client = mock_client(db, fail, max_retries=1)
    with pytest.raises(RngdError, match="connection_error"):
        client.generate("x")
    assert [r["error_code"] for r in calls(db)] == ["connection_error"] * 2


def test_disabled_or_missing_budget_never_sends(db):
    def fail(_):
        pytest.fail("sent without a reservation")

    client = mock_client(db, fail, daily_limit=0)
    with pytest.raises(RngdError, match="quota_exhausted"):
        client.generate("x")
    with pytest.raises(RngdError, match="database_required"):
        mock_client(None, fail).embed("x")
    with pytest.raises(RngdError, match="empty_input"):
        client.generate(" ")
    assert calls(db) == []


def test_daily_reset_and_scope(db, monkeypatch):
    parse = storage.time_of
    before = parse("2026-12-26T03:29:59.999999Z")
    after = parse("2026-12-26T03:30:00Z")
    now = before
    monkeypatch.setattr(
        storage, "time_of", lambda value=None: parse(value) if value is not None else now
    )
    client = mock_client(db, success, daily_limit=1, reset_utc="03:30")
    client.generate("x")
    with pytest.raises(RngdError, match="quota_exhausted"):
        client.embed("x")
    mock_client(db, success, daily_limit=1, reset_utc="03:30", quota_scope="other").embed("x")
    now = after
    client.embed("x")
    with pytest.raises(RngdError, match="quota_exhausted"):
        client.generate("x")
    assert [row["started_at"] for row in calls(db)] == [
        storage.stamp(t) for t in (before, before, after)
    ]


def test_boundary_while_waiting_for_lock(db, monkeypatch):
    parse = storage.time_of
    before, after = parse("2026-12-26T14:59:59Z"), parse("2026-12-26T15:00:00Z")
    times = iter([before, after, after, after, after])
    monkeypatch.setattr(
        storage, "time_of", lambda value=None: parse(value) if value is not None else next(times)
    )
    mock_client(db, success, daily_limit=1).generate("x")
    (row,) = calls(db)
    assert row["started_at"] == storage.stamp(after)


@pytest.mark.parametrize(
    "name,value",
    [
        ("RNGD_DAILY_LIMIT", "-1"),
        ("RNGD_DAILY_LIMIT", "1.5"),
        ("RNGD_MAX_RETRIES", "4"),
        ("RNGD_MAX_RETRIES", "-1"),
        ("RNGD_QUOTA_SCOPE", " "),
        ("RNGD_QUOTA_SCOPE", KEY),
        ("RNGD_RESET_UTC", "24:00"),
        ("RNGD_RESET_UTC", "09:60"),
    ],
)
def test_bad_budget_config(name, value, monkeypatch):
    monkeypatch.setenv(name, value)
    with pytest.raises(RngdError):
        RngdSettings.load()


def test_retry_after_is_not_ignored(db, monkeypatch):
    monkeypatch.setattr(rngd, "sleep", lambda _: pytest.fail("must defer"))
    client = mock_client(db, lambda _: httpx.Response(503, headers={"Retry-After": "60"}), max_retries=2)
    with pytest.raises(RngdError, match="retry_deferred"):
        client.generate("x")
    (row,) = calls(db)
    assert row["error_code"] == "http_503"


@pytest.mark.parametrize(
    "method,code", [("reserve_call", "reservation_failed"), ("finish_call", "recording_failed")]
)
def test_database_failure_stops_sending(db, monkeypatch, method, code):
    sent = []

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError(KEY)

    def send(request):
        sent.append(request.url.path)
        return httpx.Response(503)

    monkeypatch.setattr(db, method, fail)
    client = mock_client(db, send, max_retries=2, daily_limit=1)
    with pytest.raises(RngdError, match=code) as exc:
        client.generate("x")
    assert KEY not in "".join(traceback.format_exception(exc.value))
    if method == "finish_call":
        assert calls(db)[0]["outcome"] == "started"
        with pytest.raises(RngdError, match="quota_exhausted"):
            client.generate("x")
        assert len(sent) == 1
    else:
        assert sent == calls(db) == []


def test_legacy_config_uses_team_defaults(config):
    lines = config.read_text(encoding="utf-8").splitlines()[:6]
    config.write_text("\n".join(lines), encoding="utf-8")
    cfg = RngdSettings.load()
    assert (cfg.daily_limit, cfg.quota_scope, cfg.reset_utc, cfg.max_retries) == (
        10000,
        "team",
        "15:00",
        1,
    )
