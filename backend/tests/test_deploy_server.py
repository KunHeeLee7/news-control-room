"""Server runner tests in a private folder. No real settings, network or model call."""

import json
import os
import signal
import socket
import sys

import pytest
from fastapi.testclient import TestClient
from test_launch import CHILD, KEY, MAIL, answers, build, home, until  # noqa: F401 - home is a fixture

from app import deploy_server as deploy
from app import launch, news_loop, rngd, sec_annual, service_status
from app.main import create_app
from app.schemas import HISTORY

SITE = "https://screen.example.app"
HOST = "studio.example.ts.net"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("RNGD_API_KEY", KEY)
    monkeypatch.setenv("SEC_CONTACT_EMAIL", MAIL)
    monkeypatch.setattr(deploy, "create_rngd_app", lambda: create_app(launch.open_data()))
    answers(monkeypatch)


@pytest.fixture
def signals():
    old = {n: signal.getsignal(n) for n in launch.STOPS}
    yield
    for name, handler in old.items():
        signal.signal(name, handler)


@pytest.fixture
def port(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as free:
        number = free.getsockname()[1]
    monkeypatch.setenv("DEPLOY_PORT", str(number))
    return number


@pytest.fixture
def client(env):
    with TestClient(deploy.service_app([HOST], [SITE]), base_url=f"https://{HOST}") as client:
        yield client


@pytest.mark.parametrize("key", ["RNGD_API_KEY", "SEC_CONTACT_EMAIL"])
@pytest.mark.parametrize("value", [None, " "])
def test_missing_setting_stops_without_asking(env, monkeypatch, key, value):
    monkeypatch.delenv(key) if value is None else monkeypatch.setenv(key, value)
    # answers() fails on any prompt.
    with pytest.raises(launch.Stop, match=key):
        deploy.settings()
    assert not rngd.ENV_FILE.exists()


def test_settings_need_no_file(env):
    assert deploy.settings() == MAIL and not rngd.ENV_FILE.exists()
    assert rngd.RngdSettings.load().model == launch.GENERATOR


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("DEPLOY_HOSTS", "*"),
        ("DEPLOY_HOSTS", "*.ts.net"),
        ("DEPLOY_HOSTS", f"https://{HOST}"),
        ("DEPLOY_ORIGINS", "*"),
        ("DEPLOY_ORIGINS", "http://screen.example.app"),
        ("DEPLOY_ORIGINS", f"{SITE}/"),
        ("DEPLOY_PORT", "80"),
        ("DEPLOY_PORT", "many"),
    ],
)
def test_unsafe_address_stops_the_start(env, signals, monkeypatch, capsys, key, value):
    monkeypatch.setenv(key, value)
    assert deploy.main() == 1 and key in capsys.readouterr().out


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0"])
def test_used_port_stops_the_start(env, signals, monkeypatch, capsys, address):
    with socket.create_server((address, 0)) as busy:
        number = busy.getsockname()[1]
        monkeypatch.setenv("DEPLOY_PORT", str(number))
        assert deploy.main() == 1
    assert str(number) in capsys.readouterr().out


def test_only_one_server(env, signals, port, home, capsys):  # noqa: F811
    with news_loop.exclusive(home / "launcher"):
        assert deploy.main() == 1
    assert "이미 실행" in capsys.readouterr().out


def test_known_host_and_site_only(client):
    good = client.get("/health", headers={"Origin": SITE})
    assert good.json()["mode"] == "live" and good.headers["access-control-allow-origin"] == SITE
    assert (
        "access-control-allow-origin"
        not in client.get("/health", headers={"Origin": "https://bad.app"}).headers
    )
    assert client.get("/health", headers={"Host": "bad.example.org"}).status_code == 400
    asks = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    assert client.options("/ask", headers={"Origin": SITE} | asks).status_code == 200
    assert client.options("/ask", headers={"Origin": "https://bad.app"} | asks).status_code == 400


def test_only_the_context_window_limits_questions(client):
    def ask(body):
        return client.post(
            "/ask", content=body, headers={"Origin": SITE, "Content-Type": "application/json"}
        )

    question = b'{"question": "\xea\xb8\x88\xeb\xa6\xac"}'
    full = question.ljust(deploy.CONTEXT_TOKENS)
    assert [ask(question).status_code for _ in range(30)] == [200] * 30
    reply = ask(full)
    assert reply.status_code == 200
    assert "x-chat-history" in reply.headers["access-control-expose-headers"].lower()
    for body in (full + b" ", (part for part in (full, b" "))):
        reply = ask(body)
        assert reply.status_code == 413 and reply.headers["access-control-allow-origin"] == SITE


def test_longest_accepted_talk_fits_the_window():
    turn = {"question": "가" * 500, "answer": "가" * 1600}
    talk = {"question": "가" * 500, "history": [turn] * HISTORY}
    assert len(json.dumps(talk, ensure_ascii=False).encode()) < deploy.CONTEXT_TOKENS / 3


@pytest.mark.skipif(os.name == "nt", reason="the server runs on POSIX")
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM"])
def test_run_survives_hangup_and_worker_crash(home, env, signals, port, monkeypatch, capsys, name):  # noqa: F811
    """No terminal, a closed terminal, a killed worker, then an orderly stop."""
    build(monkeypatch, sec_annual.COMPANIES, (), done=True)
    monkeypatch.setattr(launch.Worker, "command", (sys.executable, "-c", CHILD))
    monkeypatch.setattr(launch, "PAUSE", 0.05)
    monkeypatch.setattr(launch, "settling", lambda worker: False)
    monkeypatch.setattr(sys, "stdin", None)
    workers, checks = [], []
    keep = launch.Worker.keep

    def restart_now(worker):
        if worker.retry_at is not None:
            worker.retry_at = 0
        keep(worker)

    monkeypatch.setattr(launch.Worker, "keep", restart_now)

    def view(db, worker, ready, url):
        if worker.alive() and worker.process.pid not in [p.pid for p in workers]:
            until(lambda: worker.log.read_text().count("ready") == len(workers) + 1)
            workers.append(worker.process)
            checks.append(service_status.server_part(url)[0])
            if len(workers) == 1:
                os.kill(os.getpid(), signal.SIGHUP)
                worker.process.kill()
            else:
                os.kill(os.getpid(), getattr(signal, name))
        return {"작업자": ("정상", "")}

    monkeypatch.setattr(deploy, "look", view)
    assert deploy.main() == 0
    assert checks == ["정상", "정상"] and len(workers) == 2
    assert workers[0].returncode == -signal.SIGKILL and workers[1].returncode == 0
    [log] = (home / "diagnostics").iterdir()
    assert log.read_text().count("closed in order") == 1
    out = capsys.readouterr().out
    assert "모두 껐습니다" in out and KEY not in out + log.read_text()
    assert not launch.RUNNING.exists() and not rngd.ENV_FILE.exists()
