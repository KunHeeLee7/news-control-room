import json
import logging
import sys
import traceback

import httpx
import pytest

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
}


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(rngd, "ENV_FILE", path)
    for name in SAMPLE:
        monkeypatch.delenv(name, raising=False)
    path.write_text("".join(f"{k}={v}\n" for k, v in SAMPLE.items()), encoding="utf-8")
    return path


def mock_client(handler):
    return RngdClient(RngdSettings.load(), transport=httpx.MockTransport(handler))


def test_separate_requests(monkeypatch, caplog):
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

    client = mock_client(handle)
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
def test_failure_is_safe_and_single_attempt(failure, expected, caplog):
    calls = []
    caplog.set_level(logging.DEBUG)

    def handle(request):
        calls.append(request.url.path)
        if isinstance(failure, type):
            raise failure(KEY, request=request)
        return httpx.Response(failure, headers={"Location": "https://other.test/"}, text=KEY)

    with pytest.raises(RngdError) as exc:
        mock_client(handle).generate("x")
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
def test_reject_invalid_generation(payload):
    with pytest.raises(RngdError) as exc:
        mock_client(lambda _: httpx.Response(200, json=payload)).generate("test")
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
def test_embedding_validation(raw, code):
    body = '{"data":[{"embedding":' + raw + "}]}"
    with pytest.raises(RngdError, match=code):
        mock_client(lambda _: httpx.Response(200, text=body)).embed("x")


@pytest.mark.parametrize("operation", ["embed", "generate"])
def test_empty_input_does_not_send(operation):
    client = mock_client(lambda _: pytest.fail("unexpected request"))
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
def test_never_send_key_in_input(operation):
    client = mock_client(lambda _: pytest.fail("unexpected request"))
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
