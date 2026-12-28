"""Launcher tests in a private folder. No real settings, network, model call or service data."""

import importlib.util
import io
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import annual_setup, launch, news_loop, project_key, rngd, sec_annual, service_status, snapshots
from app import db as storage_db
from app import storage_policy as storage
from app.db import Database, stamp, time_of
from app.main import create_app
from app.rngd import RngdError

KEY = "only-for-local-testing"
MAIL = "person@example.org"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    before = dict(os.environ)
    for name in list(os.environ):
        if name.startswith(("RNGD_", "SEC_")):
            del os.environ[name]
    data = tmp_path / "data"
    data.mkdir()
    for module in (rngd, annual_setup):
        monkeypatch.setattr(module, "ENV_FILE", tmp_path / ".env")
    for module in (launch, annual_setup, service_status, news_loop):
        monkeypatch.setattr(module, "LIVE", data / "news.sqlite3")
    monkeypatch.setattr(launch, "HOME", data)
    monkeypatch.setattr(launch, "RUNNING", data / "service.json")
    yield data
    os.environ.clear()
    os.environ.update(before)


def answers(monkeypatch, *, keys=(), mails=(), check=lambda key: (True, True)):
    """Running out of answers fails the test, so every extra question is noticed."""
    keys, mails = iter(keys), iter(mails)

    def verdict(client):
        result = check(client.settings.api_key)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(project_key, "secret", lambda _: next(keys))
    monkeypatch.setattr("builtins.input", lambda _: next(mails))
    monkeypatch.setattr(rngd.RngdClient, "check_models", verdict)


def save(text):
    rngd.ENV_FILE.write_text(text, encoding="utf-8")


# 키와 이메일


def test_ask_check_and_save_once(monkeypatch, capsys):
    answers(
        monkeypatch,
        keys=["two words", "wrong-key", KEY],
        mails=["not-an-email", MAIL],
        check=lambda key: (True, True) if key == KEY else RngdError("http_error", 401),
    )
    assert launch.settings() == MAIL
    assert rngd.project_key() == KEY and sec_annual.saved_contact() == MAIL
    if os.name != "nt":
        assert rngd.ENV_FILE.stat().st_mode & 0o777 == 0o600
    saved = rngd.ENV_FILE.read_bytes()
    assert launch.settings() == MAIL and rngd.ENV_FILE.read_bytes() == saved
    shown = str(capsys.readouterr())
    assert (
        "쓸 수 없는 글자" in shown
        and "받아 주지 않습니다" in shown
        and "이메일 형식이 아닙니다" in shown
    )
    assert not any(value in shown for value in (KEY, MAIL, "wrong-key", "two words"))


@pytest.mark.parametrize(
    ("typed", "result", "why"),
    [
        ([""], None, "입력하지 않았습니다"),
        ([KEY], RngdError("timeout"), "저장하지 않았습니다"),
        ([KEY], RngdError("retry_deferred", 503), "저장하지 않았습니다"),
        ([KEY] * 3, RngdError("http_error", 403), "받아 주지 않습니다"),
        ([KEY] * 3, (True, False), "모델을 쓸 수 없습니다"),
        ([KEY], RngdError("http_error", 404), "설정이 맞지 않습니다"),
    ],
)
def test_unconfirmed_key_is_not_saved(monkeypatch, typed, result, why):
    answers(monkeypatch, keys=typed, check=lambda _: result)
    with pytest.raises(launch.Stop, match=why):
        launch.settings()
    assert not rngd.project_key(required=False)


@pytest.mark.parametrize("failure", [RngdError("connection_error"), RngdError("http_error", 502)])
def test_saved_key_survives_an_outage(monkeypatch, capsys, failure):
    save(f"RNGD_API_KEY={KEY}\nSEC_CONTACT_EMAIL={MAIL}\n")
    answers(monkeypatch, check=lambda _: failure)
    assert launch.settings() == MAIL
    assert "연결되면 이어집니다" in capsys.readouterr().out
    # A short settings file must be enough for the question server too.
    assert rngd.RngdSettings.load().embedding_model == annual_setup.MODEL


def test_rejected_saved_key_is_kept_and_explained(monkeypatch):
    save(f"RNGD_API_KEY={KEY}\n")
    answers(monkeypatch, check=lambda _: RngdError("http_error", 401))
    with pytest.raises(launch.Stop) as error:
        launch.settings()
    assert "지우고 다시 실행" in error.value.how and rngd.project_key() == KEY
    monkeypatch.setenv("RNGD_API_KEY", "from-this-terminal")
    with pytest.raises(launch.Stop) as error:
        launch.settings()
    assert "환경변수" in error.value.how


def test_other_model_is_replaced_for_this_run_only(monkeypatch, capsys):
    save(f"RNGD_API_KEY={KEY}\nRNGD_MODEL=another/model\nSEC_CONTACT_EMAIL={MAIL}\n")
    before = rngd.ENV_FILE.read_bytes()
    answers(monkeypatch)
    launch.settings()
    assert "another/model" in capsys.readouterr().out and rngd.ENV_FILE.read_bytes() == before
    assert rngd.RngdSettings.load(api_key=KEY).model == annual_setup.GENERATOR


# 저장된 자료


def test_folder_and_space(home, monkeypatch, capsys):
    launch.place()
    free = SimpleNamespace(free=storage.WARN - 1)
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda _: free)
    launch.place()
    assert "2GB보다 적습니다" in capsys.readouterr().out
    free.free = storage.STOP - 1
    with pytest.raises(launch.Stop, match="512MB"):
        launch.place()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX folder permissions")
def test_folder_without_permission(home):
    home.chmod(0o500)
    try:
        with pytest.raises(launch.Stop, match="쓸 수 없습니다"):
            launch.place()
    finally:
        home.chmod(0o700)


@pytest.mark.parametrize(
    ("name", "why"), [("news.sqlite3.filings/usage.hold", "호출 수"), ("snapshot.json", "보관용 백업")]
)
def test_restored_usage_blocks_before_any_key_check(home, name, why):
    Database(home / "news.sqlite3")
    mark = home / name
    mark.parent.mkdir(exist_ok=True)
    mark.touch()
    with pytest.raises(launch.Stop, match=why) as error:
        launch.launch(launch.PORT)
    assert "6.5-C" in error.value.how and mark.exists()


def test_new_and_current_data(home):
    launch.open_data()
    launch.open_data()
    assert not (home / "backups").exists()


def legacy(version=3, *, documents=False):
    with closing(sqlite3.connect(launch.LIVE)) as c, c:
        c.executescript(snapshots.V1_SQL.read_text(encoding="utf-8"))
        for number, sql in snapshots.migrations():
            if number <= version:
                c.executescript(sql.read_text(encoding="utf-8"))
        c.execute(f"PRAGMA user_version={version}")
        c.execute(
            "INSERT INTO sources(name,kind,feed_url,interval_min) VALUES('Agency','official','https://example.org/a',1)"
        )
        if documents:
            c.execute("INSERT INTO companies VALUES('x','X','회사','Company','[]')")
            c.execute(
                "INSERT INTO company_documents VALUES('doc',1,'x','https://example.org','date','hash')"
            )


def expect_stop(monkeypatch):
    before = launch.LIVE.read_bytes()
    monkeypatch.setattr(Database, "upgrade", lambda self: pytest.fail("unexpected upgrade"))
    with pytest.raises(launch.Stop, match="백업|복원") as error:
        launch.open_data()
    assert "다시" in error.value.how
    assert launch.LIVE.read_bytes() == before
    assert not list((launch.HOME / "backups").glob("*-news"))


@pytest.mark.parametrize("version", [2, 3])
def test_registered_filing_without_files_stops_upgrade(home, monkeypatch, version):
    legacy(version, documents=True)
    expect_stop(monkeypatch)


@pytest.mark.parametrize(
    "folder",
    [
        "news.sqlite3.filings",
        "annual/sec",
        "news.knowledge.chroma",
        "news.sqlite3.corrections",
        "news.sqlite3.quarantine",
    ],
)
def test_partial_files_prevent_news_only_upgrade(home, monkeypatch, folder):
    legacy()
    (home / folder).mkdir(parents=True)
    expect_stop(monkeypatch)


@pytest.mark.parametrize("phase", ["backup", "restore"])
@pytest.mark.parametrize(
    "failure",
    [
        ValueError,
        KeyError,
        sqlite3.DatabaseError,
        storage.StorageFull,
        PermissionError,
        launch.IndexUnavailable,
    ],
)
def test_failed_rehearsal_stops_upgrade_and_preserves_source(home, monkeypatch, phase, failure):
    legacy(documents=True)
    calls = []

    def backup(*args, **kwargs):
        calls.append("backup")
        if phase == "backup":
            raise failure("injected")
        return {"sha256": "test"}

    def restore(*args, **kwargs):
        calls.append("restore")
        raise failure("injected")

    monkeypatch.setattr(launch.service_snapshot, "backup_locked", backup)
    monkeypatch.setattr(launch.service_snapshot, "restore", restore)
    expect_stop(monkeypatch)
    assert calls == (["backup"] if phase == "backup" else ["backup", "restore"])


@pytest.mark.parametrize("version", [1, 2, 3])
def test_news_only_upgrade_requires_checked_copy(home, monkeypatch, version):
    legacy(version)
    before = launch.LIVE.read_bytes()

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("copy failed")

    with monkeypatch.context() as m:
        m.setattr(snapshots, "copy_verified", fail)
        with pytest.raises(launch.Stop, match="백업"):
            launch.open_data()
        assert launch.LIVE.read_bytes() == before
    launch.open_data()
    [copy] = (home / "backups").rglob("news.sqlite3")
    with closing(sqlite3.connect(copy)) as c:
        assert snapshots.validate(c, demo=False) == version
        snapshots.check_integrity(c)
        assert c.execute("SELECT name FROM sources").fetchall() == [("Agency",)]
    with closing(sqlite3.connect(launch.LIVE)) as c:
        assert snapshots.validate(c, demo=False) == snapshots.LATEST_VERSION


def test_older_sec_raw_outside_current_manifest_must_still_match_name(home, monkeypatch):
    legacy(documents=True)
    ss = launch.service_snapshot
    for name in (ss.FILES, ss.INDEX, ss.SEC):
        (home / name).mkdir(parents=True)
    old = home / ss.SEC / ("a" * 64 + ".htm")
    old.write_bytes(b"changed raw")
    with pytest.raises(ValueError, match="SEC raw file changed"):
        ss.backup(home, home / "copy")
    assert not (home / "copy").exists()
    expect_stop(monkeypatch)


def test_lock_covers_backup_restore_and_upgrade(home, monkeypatch):
    legacy(documents=True)
    calls = []
    original = Database.upgrade

    def check_lock(step):
        with pytest.raises(sec_annual.Problem, match="worker_locked"), news_loop.exclusive(launch.LIVE):
            pytest.fail("second worker acquired the lock")
        calls.append(step)

    def backup(source, target):
        check_lock("backup")
        assert source == home
        return {"sha256": "checksum"}

    def restore(source, target, checksum):
        check_lock("restore")
        assert checksum == "checksum" and target != home and not target.exists()

    def upgrade(db):
        check_lock("upgrade")
        return original(db)

    monkeypatch.setattr(launch.service_snapshot, "backup_locked", backup)
    monkeypatch.setattr(launch.service_snapshot, "restore", restore)
    monkeypatch.setattr(Database, "upgrade", upgrade)
    launch.open_data()
    launch.open_data()
    assert calls == ["backup", "restore", "upgrade"]


def test_launcher_stops_before_filings_or_server(home, monkeypatch):
    legacy(documents=True)
    before = launch.LIVE.read_bytes()
    monkeypatch.setattr(launch, "STOPS", [])
    monkeypatch.setattr(launch, "settings", lambda: MAIL)
    monkeypatch.setattr(launch, "filings", lambda *_: pytest.fail("filings started"))
    monkeypatch.setattr(launch, "serve", lambda *_: pytest.fail("server started"))
    with news_loop.exclusive(launch.LIVE), pytest.raises(launch.Stop, match="이미 실행"):
        launch.launch(launch.PORT)
    assert not (home / "backups").exists()
    with pytest.raises(launch.Stop, match="전체 백업"):
        launch.launch(launch.PORT)
    assert launch.LIVE.read_bytes() == before


def test_no_news_only_backup_when_disk_space_is_low(home, monkeypatch):
    legacy()
    free = SimpleNamespace(free=storage.STOP + launch.LIVE.stat().st_size - 1)
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda _: free)
    expect_stop(monkeypatch)


def test_old_data_is_copied_before_the_upgrade(home, capsys):
    with closing(sqlite3.connect(home / "news.sqlite3")) as c, c:
        c.executescript(snapshots.V1_SQL.read_text(encoding="utf-8"))
        c.execute(
            "INSERT INTO sources(name,kind,feed_url,interval_min) VALUES('Agency','official','https://example.org/a',1)"
        )
    db = launch.open_data()
    [copy] = (home / "backups").rglob("news.sqlite3")
    for path, version in ((copy, 1), (db.path, snapshots.LATEST_VERSION)):
        with closing(sqlite3.connect(path)) as c:
            assert snapshots.validate(c, demo=False) == version
            assert c.execute("SELECT name FROM sources").fetchall() == [("Agency",)]
    assert str(copy.parent) in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["text", "other", "demo"])
def test_unknown_file_is_never_changed(home, kind):
    path = home / "news.sqlite3"
    if kind == "text":
        path.write_bytes(b"not a database" * 100)
    elif kind == "other":
        with closing(sqlite3.connect(path)) as c:
            c.execute("CREATE TABLE notes(id)")
    else:
        Database(path, demo=True)
    before = path.read_bytes()
    with pytest.raises(launch.Stop, match="그대로 두었습니다"):
        launch.open_data()
    assert path.read_bytes() == before


def test_locked_file(home, monkeypatch):
    launch.open_data()
    monkeypatch.setattr(
        launch, "Database", lambda _: (_ for _ in ()).throw(sqlite3.OperationalError("locked"))
    )
    with pytest.raises(launch.Stop, match="쓸 수 없습니다. .locked"):
        launch.open_data()


# 공시


def build(monkeypatch, before, after, report=None, done=False):
    """Replace only the outside work. Return the modes that were requested."""
    states = iter([before, after])
    modes = []

    def setup(mode, *, service, contact):
        modes.append((mode, service, contact))
        print("AAPL saved 2026-01-01 100\nNVDA", end=" ")
        print("saved 2026-01-01 100\nsomething else")
        if isinstance(report, Exception):
            raise report
        return report or {"companies": {}}

    monkeypatch.setattr(launch, "ready_companies", lambda _: {k.lower() for k in next(states)})
    monkeypatch.setattr(launch, "downloaded", lambda _: done)
    monkeypatch.setattr(annual_setup, "anchors", lambda _: {})
    monkeypatch.setattr(annual_setup, "setup", setup)
    return modes


def test_complete_filings_need_no_work(monkeypatch):
    modes = build(monkeypatch, sec_annual.COMPANIES, (), done=True)
    assert launch.filings(None, MAIL) == 10 and not modes


@pytest.mark.parametrize(("done", "mode"), [(False, "run"), (True, "index")])
def test_missing_filings_are_built(monkeypatch, capsys, done, mode):
    modes = build(monkeypatch, ("AAPL",), sec_annual.COMPANIES, done=done)
    assert launch.filings(None, MAIL) == 10 and modes == [(mode, True, MAIL)]
    out = capsys.readouterr().out
    assert "공시 받기 1/10\n  공시 받기 2/10\n" in out and "something" not in out and MAIL not in out


@pytest.mark.parametrize(
    ("report", "how"),
    [
        ({"companies": {"NFLX": {"status": "http_403"}}}, "최소 15분"),
        ({"companies": {"NFLX": {"status": "ConnectError"}}}, "인터넷 연결"),
        ({"companies": {"NFLX": {"status": "registered"}}, "error": "connection_error"}, "인터넷 연결"),
        ({"companies": {"NFLX": {"status": "registered"}}, "error": "quota_exhausted"}, "내일"),
        ({"companies": {}, "error": "incomplete"}, "incomplete"),
        (sec_annual.Problem("unreadable_config"), "unreadable_config"),
    ],
)
def test_partial_or_failed_filings(home, monkeypatch, capsys, report, how):
    most = [key for key in sec_annual.COMPANIES if key != "NFLX"]
    build(monkeypatch, (), most, report)
    assert launch.filings(None, MAIL) == 9
    out = capsys.readouterr().out
    assert "넷플릭스 공시는 아직" in out and how in out
    build(monkeypatch, (), (), {"companies": {"AAPL": {"status": "http_429"}}})
    with pytest.raises(launch.Stop) as error:
        launch.filings(None, MAIL)
    assert "최소 15분" in error.value.how


@pytest.mark.parametrize("code", ["http_403", "http_429", "http_503"])
def test_install_shows_shared_sec_deadline(home, monkeypatch, code):
    now = time_of("2026-12-28T14:30:00Z")
    deadline = now + timedelta(hours=2, microseconds=1)
    monkeypatch.setattr(launch, "time_of", lambda: now)
    path = home / "annual/sec-wait.json"
    sec_annual.record(path, {"code": code, "until": stamp(deadline)})
    original = path.read_bytes()
    report = {"companies": {"AAPL": {"status": code}}}
    text = launch.advice(report, ["AAPL"])
    expected = (deadline + timedelta(seconds=1)).astimezone()
    assert f"{expected:%Y-%m-%d %H:%M:%S}" in text
    assert "10분 뒤" not in text
    monkeypatch.setattr(launch, "time_of", lambda: deadline)
    assert "시간이 지났습니다" in launch.advice(report, ["AAPL"])
    assert path.read_bytes() == original
    path.write_bytes(b"bad")
    assert "기록을 확인할 수 없습니다" in launch.advice(report, ["AAPL"])


def test_service_restores_one_raw_on_next_sec_check(home, monkeypatch, capsys):
    """Real launcher and worker paths, one cold source, offline transport, no model requests."""
    import httpx
    from test_annual_setup import Stub, html, listing, sample

    from app import annual_sync, sec_watch

    db = launch.open_data()
    folder = home / "annual/sec"
    folder.mkdir(parents=True)
    parts, entry, raw = sample(folder, db)
    sec_annual.record(folder / "manifest.json", {"companies": {"AAPL": dict(entry, status="saved")}})
    for module in (launch, annual_setup, annual_sync):
        monkeypatch.setattr(module, "MODEL", "stub")
        monkeypatch.setattr(module, "DIM", 16)
    for module in (sec_annual, annual_setup, sec_watch):
        monkeypatch.setattr(module, "COMPANIES", {"AAPL": sec_annual.COMPANIES["AAPL"]})
    monkeypatch.setattr(annual_sync, "LIVE", db.path)
    monkeypatch.setattr(annual_setup, "live_client", lambda **_: pytest.fail("unexpected model"))
    with closing(launch.FilingIndex(db, model="stub", dimension=16)) as index:
        index.index_version("aapl", parts[0].document_id, 1, embed=Stub().embed)
    raw.unlink()
    urls = []
    doc = listing()
    for column in doc["filings"]["recent"].values():
        column[:] = [column[2]]
    responses = iter(
        [httpx.Response(503), httpx.Response(200, content=html()), httpx.Response(200, json=doc)]
    )

    def reply(req):
        urls.append(str(req.url))
        return next(responses)

    client = httpx.Client

    def make_client(**kwargs):
        return client(**(kwargs | {"transport": httpx.MockTransport(reply)}))

    monkeypatch.setattr(httpx, "Client", make_client)
    from test_news_loop import wall_clock

    clock = wall_clock(monkeypatch, time_of())
    assert launch.filings(db, MAIL) == 1
    assert not launch.downloaded(db) and not raw.exists()
    assert "백업 준비가 미완료" in capsys.readouterr().out
    clock["wall"] += timedelta(minutes=14)
    assert news_loop.sync_sec(db, object(), MAIL) == {"AAPL": "http_503"}
    assert urls == [entry["url"]] and not raw.exists()
    clock["wall"] += timedelta(minutes=1)
    assert news_loop.sync_sec(db, object(), MAIL) == {"AAPL": "ok"}
    assert launch.downloaded(db) and raw.read_bytes() == html()
    assert launch.filings(db, MAIL) == 1
    assert urls == [entry["url"], entry["url"], "https://data.sec.gov/submissions/CIK0000320193.json"]


def test_empty_and_unreadable_index(home):
    db = launch.open_data()
    assert launch.ready_companies(db) == set() and not launch.downloaded()
    (home / "news.knowledge.chroma" / "chroma.sqlite3").write_bytes(b"damaged" * 1000)
    code = (
        "from app import launch, db; from pathlib import Path; import sys\n"
        "launch.LIVE = Path(sys.argv[1])\n"
        "try: launch.ready_companies(db.Database(launch.LIVE))\n"
        "except launch.Stop as exc: print(exc.how)"
    )
    # Chroma caches an open client per folder, so read the damaged one in a new process.
    done = subprocess.run(
        [sys.executable, "-c", code, str(db.path)],
        check=False,
        cwd=launch.ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=os.environ | {"PYTHONUTF8": "1"},
    )
    assert "news.knowledge.chroma 폴더의 이름을 바꾸고" in done.stdout


# 서버와 포트


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0"])
def test_used_port_is_skipped(capsys, address):
    with socket.create_server((address, 0)) as other:
        first = other.getsockname()[1]
        sock, port = launch.open_port(first)
        sock.close()
    assert port > first and f"{port}번으로 엽니다" in capsys.readouterr().out


def test_no_free_port(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect_ex", lambda *_: 0)
    with pytest.raises(launch.Stop) as error:
        launch.open_port(launch.PORT)
    assert "--port" in error.value.how


def test_screen_and_api_on_one_address(home, monkeypatch, tmp_path):
    site = tmp_path / "dist"
    site.mkdir()
    (site / "index.html").write_text("<p>screen</p>")
    monkeypatch.setattr(launch, "SITE", site)
    monkeypatch.setattr(launch, "create_rngd_app", lambda: create_app(launch.open_data()))
    with TestClient(launch.service_app(), base_url="http://127.0.0.1:8321") as client:
        page = client.get("/")
        assert "screen" in page.text and page.headers["cache-control"] == "no-cache"
        assert client.get("/health").json()["mode"] == "live"
        assert client.get("/missing").status_code == 404
        assert client.get("/", headers={"host": "example.org"}).status_code == 400


def test_only_one_launcher(home):
    with news_loop.exclusive(home / "launcher"), pytest.raises(launch.Stop, match="이미 실행 중"):
        launch.launch(launch.PORT)


def test_missing_screen(monkeypatch, tmp_path):
    monkeypatch.setattr(launch, "SITE", tmp_path / "none")
    with pytest.raises(launch.Stop, match="화면 파일"):
        launch.serve(None, 10, launch.PORT)


# 작업자 프로세스


CHILD = (
    "import sys, time\n"
    "from app import launch, news_loop\n"
    "def wait(args):\n"
    "    try:\n"
    "        print('ready', *args, flush=True); time.sleep(60)\n"
    "    except KeyboardInterrupt:\n"
    "        print('closed in order', flush=True); return 0\n"
    "news_loop.cli = wait\n"
    "raise SystemExit(launch.run_worker())\n"
)
PARENT = (
    "import sys, time\n"
    "from pathlib import Path\n"
    "from app import launch\n"
    "launch.HOME = Path(sys.argv[1])\n"
    "launch.Worker.command = (sys.executable, '-c', sys.argv[2])\n"
    "worker = launch.Worker(); worker.start()\n"
    "print(worker.process.pid, flush=True); time.sleep(60)\n"
)


def until(check, limit=20):
    end = time.monotonic() + limit
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


def test_worker_closes_in_order(home, monkeypatch):
    monkeypatch.setattr(launch.Worker, "command", (sys.executable, "-c", CHILD))
    worker = launch.Worker()
    worker.keep()
    until(lambda: "ready" in worker.log.read_text())
    worker.stop()
    log = worker.log.read_text()
    assert worker.process.returncode == 0 and "closed in order" in log
    # The worker runs without its own cap and never receives a key or an address on its command line.
    assert "ready --service --sync --daily" in log and "--budget" not in log


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX process checks")
def test_worker_ends_when_the_launcher_is_killed(home):
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT, str(home), CHILD],
        cwd=launch.ROOT,
        stdout=subprocess.PIPE,
        text=True,
    )
    with parent:
        child = int(parent.stdout.readline())
        [log] = (home / "diagnostics").iterdir()
        until(lambda: "ready" in log.read_text())
        parent.kill()
    until(lambda: "closed in order" in log.read_text())

    def gone():
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return True

    until(gone)


def test_failed_worker_waits_longer_each_time(home, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(launch.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(
        launch.Worker, "command", (sys.executable, "-c", "print('Worker stopped worker_locked')")
    )
    worker = launch.Worker()
    for wait in (5, 20, 80, 300, 300):
        worker.keep()
        worker.process.wait()
        worker.keep()
        assert worker.retry_at - now[0] == wait and "다른 창에서" in worker.why
        now[0] += wait - 1
        worker.keep()
        assert worker.retry_at is not None
        now[0] += 1
    monkeypatch.setattr(launch.Worker, "command", (sys.executable, "-c", "raise ValueError('bug')"))
    worker.keep()
    worker.process.wait()
    now[0] += 700
    worker.keep()
    # A long healthy run starts the count again.
    assert worker.retry_at - now[0] == 5 and str(worker.log) in worker.why
    worker.stop()


# 상태 표시


def cycle(**kw):
    base = {
        "end": stamp(),
        "stop": "idle",
        "maintenance": {},
        "model": {"trouble": None, "answered": stamp()},
        "budget": {"reset": stamp()},
    }
    return base | kw


@pytest.mark.parametrize(
    ("last", "part", "state"),
    [
        ({}, "RNGD 키", "정상"),
        ({"model": {"trouble": "http_401", "answered": None}}, "RNGD 키", "거절"),
        ({"model": {"trouble": "timeout", "answered": None}}, "RNGD 키", "끊김"),
        ({}, "오늘 분석 몫", "여유"),
        ({"stop": "budget"}, "오늘 분석 몫", "소진"),
        ({}, "공시", "미확인"),
        ({"maintenance": {"index": "incomplete"}}, "공시", "부분"),
        ({"maintenance": {"index": "ready", "sec": {"AAPL": "ok"}}}, "공시", "확인 못 함"),
        (
            {"maintenance": {"index": "ready", "sec": {"AAPL": "ok", "AMD": "ConnectError"}}},
            "공시",
            "확인 못 함",
        ),
        ({"maintenance": {"index": "ready", "sec_error": "OSError"}}, "공시", "확인 못 함"),
        ({}, "작업자", "정상"),
        ({"end": "2026-01-01T00:00:00Z"}, "작업자", "정상"),
    ],
)
def test_each_part_is_reported_separately(home, monkeypatch, last, part, state):
    db = launch.open_data()
    worker = SimpleNamespace(
        alive=lambda: True, began=stamp(), since="2026", started=time.monotonic(), log="log", why=""
    )
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", ""))
    assert service_status.settling(worker)
    assert set(service_status.look(db, worker, 10, "")) == {"서버", "작업자", "저장 공간"}
    sec_annual.record(home / "worker.json", {"start": stamp(), "cycles": [cycle(**last)]})
    assert not service_status.settling(worker)
    assert service_status.look(db, worker, 10, "")[part][0] == state


@pytest.mark.parametrize(
    ("maintenance", "ready", "state"),
    [
        ({}, 10, "미확인"),
        ({}, 9, "부분"),
        ({"index": "ready"}, 10, "미확인"),
        ({"sec": dict.fromkeys(sec_annual.COMPANIES, "ok")}, 10, "미확인"),
        ({"index": "ready", "sec": {}}, 10, "확인 못 함"),
        ({"index": "ready", "sec": {"AAPL": "ok"}}, 10, "확인 못 함"),
        ({"index": "ready", "sec": dict.fromkeys(sec_annual.COMPANIES, "ok")}, 9, "부분"),
        ({"index": "ready", "sec": dict.fromkeys(sec_annual.COMPANIES, "ok")}, 10, "정상"),
        (
            {"index": "ready", "sec": dict.fromkeys(sec_annual.COMPANIES, "ok") | {"OTHER": "ok"}},
            10,
            "확인 못 함",
        ),
        ({"index": "unavailable", "sec": dict.fromkeys(sec_annual.COMPANIES, "ok")}, 10, "부분"),
    ],
)
def test_filing_state_requires_both_checks(maintenance, ready, state):
    result, text = service_status.filing_part([cycle(maintenance=maintenance)], ready)
    assert result == state
    if state == "부분":
        assert "준비됐습니다" not in text


def test_filing_notices_when_only_one_side_recovers(home, monkeypatch, capsys):
    """Replay the same partial state, then change only SEC, then recover the index."""
    db = launch.open_data()
    worker = launch.Worker()
    monkeypatch.setattr(worker, "alive", lambda: True)
    monkeypatch.setattr(worker, "keep", lambda: None)
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", "응답"))
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    at = stamp()
    healthy = dict.fromkeys(sec_annual.COMPANIES, "ok")
    lost = {"AAPL": "http_503"}
    frames = iter(
        [(9, lost), (9, lost), (9, healthy), (10, healthy), (10, healthy), (10, lost), (10, healthy)]
    )

    def advance(_):
        item = next(frames, None)
        if item is None:
            return True
        n, results = item
        checks = {
            "sec": {"at": at, "results": results},
            "index": {"at": at, "state": "ready", "ready": n},
        }
        sec_annual.record(
            home / "worker.json", {"start": at, "cycles": [cycle()], "filing_checks": checks}
        )
        return False

    assert not advance(0)
    launch.watch(
        SimpleNamespace(wait=advance),
        SimpleNamespace(started=True),
        worker,
        partial(service_status.look, db, worker, 9, ""),
        "",
    )
    lines = [line for line in capsys.readouterr().out.splitlines() if "공시:" in line]
    assert len(lines) == 5
    assert "9/10" in lines[0] and "실패" in lines[0]
    assert "9/10" in lines[1] and "모두 확인" in lines[1]
    assert [i for i, line in enumerate(lines) if "정상" in line] == [2, 4]
    assert "실패" in lines[3]
    monkeypatch.setattr(worker, "alive", lambda: False)
    assert service_status.look(db, worker, 10, "")["공시"][0] == "미확인"


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"index": None},
        {"index": {"state": "ready", "at": stamp()}},
        {"index": {"state": "ready", "ready": True, "at": stamp()}},
        {"sec": {"at": stamp(), "results": None}},
        {"sec": {"at": stamp(), "results": {"AAPL": []}}},
    ],
)
def test_incomplete_worker_evidence_cannot_pass(bad):
    at = stamp()
    checks = {
        "sec": {"at": at, "results": dict.fromkeys(sec_annual.COMPANIES, "ok")},
        "index": {"at": at, "state": "ready", "ready": 10},
    }
    candidate = checks | bad if isinstance(bad, dict) else bad
    status, text = service_status.filing_part([], 10, candidate)
    assert status != "정상" and "정상" not in text


def test_old_report_stuck_worker_and_sources(home, monkeypatch, capsys):
    db = launch.open_data()
    for url in service_status.SOURCES:
        db.source(url, "official", url, 15)
    with db.transaction(True) as c:
        c.execute("UPDATE sources SET last_success_at='2026-01-02T03:04:05Z'")
        c.execute("UPDATE sources SET last_error='http_503|2026-01-02T03:19:05Z' WHERE id=1")
    sec_annual.record(home / "worker.json", {"start": stamp(), "cycles": [cycle(stop="budget")]})
    worker = SimpleNamespace(
        alive=lambda: True, began=stamp(), since="2026", started=time.monotonic(), log="log", why=""
    )
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", "응답"))
    parts = service_status.look(db, worker, 10, "")
    assert "오늘 분석 몫" not in parts
    assert [parts[name][0] for name in service_status.SOURCES.values()] == ["오류"] + ["정상"] * 4
    worker.started -= service_status.STUCK + 1
    assert service_status.look(db, worker, 10, "")["작업자"][0] == "늦음"
    worker.alive, worker.why = lambda: False, "이유"
    parts = service_status.look(db, worker, 10, "")
    service_status.show(parts)
    out = capsys.readouterr().out
    assert "작업자: 이유" in out and "http_503)" in out and "1월 2일" in out and "None" not in out


@pytest.mark.parametrize("steady", [False, True])
def test_waking_up_is_not_reported_as_a_stuck_worker(home, monkeypatch, capsys, steady):
    """After a sleep the last round is old for a moment. The next round speaks for the worker."""
    clock_now = {"wall": time_of(), "steady": 5000.0}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock_now["wall"].astimezone(tz)

    def pass_time(minutes, awake=True):
        clock_now["wall"] += timedelta(minutes=minutes)
        clock_now["steady"] += 60 * minutes if awake else 0

    db = launch.open_data()
    fake = SimpleNamespace(monotonic=lambda: clock_now["steady"])
    monkeypatch.setattr(storage_db, "datetime", Clock)
    monkeypatch.setattr(launch, "time", fake)
    monkeypatch.setattr(service_status, "time", fake)
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", "응답"))
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    worker = launch.Worker()
    monkeypatch.setattr(worker, "alive", lambda: True)
    monkeypatch.setattr(worker, "keep", lambda: None)
    start = stamp()

    def finish_round():
        sec_annual.record(home / "worker.json", {"start": start, "cycles": [cycle(end=stamp())]})

    finish_round()
    turns = [
        lambda: pass_time(20 / 60),
        lambda: pass_time(75, awake=steady),
        lambda: pass_time(5 / 60),
        lambda: (pass_time(5 / 60), finish_round()),
        lambda: pass_time(5 / 60),
    ]
    stop = SimpleNamespace(wait=lambda _: not turns or bool(turns.pop(0)()) and False)
    worker.started -= 3600  # It ran for an hour before the sleep.
    launch.watch(
        stop, SimpleNamespace(started=True), worker, partial(service_status.look, db, worker, 10, ""), ""
    )
    out = capsys.readouterr().out
    assert out.count("부터 멈춰 있었습니다. 그동안 나온 발표를 확인합니다.") == 1
    assert out.count("지금 상태") == 2 and "째 소식이 없습니다" not in out


@pytest.mark.parametrize(("days", "state"), [(3, "빈 구간"), (31, "정상")])
def test_releases_that_left_the_list_are_told(days, state):
    end = time_of() - timedelta(days=days)
    row = {
        "last_success_at": stamp(),
        "last_error": None,
        "cursor_value": json.dumps({"gap": [stamp(end - timedelta(days=9)), stamp(end)]}),
    }
    found, text = service_status.source_part(row)
    assert found == state and ("목록에서 이미 빠졌을 수 있습니다" in text) == (state == "빈 구간")
    assert service_status.source_part(row | {"last_error": f"network|{stamp()}"})[0] == "오류"
    assert service_status.source_part(row | {"last_success_at": None})[1] == "처음 확인하는 중입니다."


def test_sec_without_a_connection_is_not_said_to_wait_six_hours():
    lost = cycle(maintenance={"index": "ready", "sec": {"AAPL": "ConnectError"}})
    slow = cycle(maintenance={"index": "ready", "sec": {"AAPL": "http_503"}})
    assert "연결되면 바로 다시 확인합니다" in service_status.filing_part([lost], 10)[1]
    assert "6시간 안에 다시 확인합니다" in service_status.filing_part([slow], 10)[1]


def test_server_answer_is_really_requested(monkeypatch):
    class Reply(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/" else self.server.code)
            self.end_headers()

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Reply) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        for server.code, state in ((200, "정상"), (503, "오류")):
            assert service_status.server_part(url)[0] == state
        server.shutdown()
    assert service_status.server_part(url)[0] == "오류"


@pytest.mark.parametrize("name", launch.STOPS)
def test_whole_run_and_stop(home, monkeypatch, tmp_path, capsys, name):
    """Serve, look once, then a stop signal ends the server and the child."""
    site = tmp_path / "dist"
    site.mkdir()
    (site / "index.html").write_text("<p>screen</p>")
    save(f"RNGD_API_KEY={KEY}\nSEC_CONTACT_EMAIL={MAIL}\n")
    answers(monkeypatch)
    build(monkeypatch, sec_annual.COMPANIES, (), done=True)
    report = f"{{'start': db.stamp(), 'cycles': [{cycle()!r} | {{'end': db.stamp()}}]}}"
    child = CHILD.replace(
        "print('ready'",
        f"sec_annual.record(Path({str(home / 'worker.json')!r}), {report}); print('ready'",
    )
    child = "from pathlib import Path\nfrom app import db, sec_annual\n" + child
    monkeypatch.setattr(launch.Worker, "command", (sys.executable, "-c", child))
    monkeypatch.setattr(launch, "SITE", site)
    monkeypatch.setattr(launch, "create_rngd_app", lambda: create_app(launch.open_data()))
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    looks = []

    def look(*args):
        looks.append(launch.RUNNING.read_text())
        parts = service_status.look(*args)
        signal.raise_signal(name)
        return parts

    monkeypatch.setattr(launch, "look", look)
    monkeypatch.setattr(launch, "PAUSE", 0.1)
    old = {n: signal.signal(n, signal.SIG_IGN) for n in launch.STOPS}
    try:
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        launch.launch(port)
    finally:
        for n, handler in old.items():
            signal.signal(n, handler)
    out = capsys.readouterr().out
    assert [out.count(f"[{n}/6]") for n in (3, 4, 5, 6)] == [1] * 4
    assert "서버: 화면과 카드 목록이 응답합니다." in out and "모두 껐습니다" in out
    assert str(port) in looks[0] and not launch.RUNNING.exists()
    [log] = (home / "diagnostics").iterdir()
    assert "closed in order" in log.read_text() and KEY not in out + log.read_text()


# 맨 위 폴더의 start.py


@pytest.fixture
def start(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("start_command", ROOT / "start.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("backend/data", "frontend/node_modules"):
        (tmp_path / name).mkdir(parents=True)
    monkeypatch.setattr(module, "BACKEND", tmp_path / "backend")
    monkeypatch.setattr(module, "FRONTEND", tmp_path / "frontend")
    return module


@pytest.mark.parametrize(
    ("version", "fine"),
    [("v20.19.0", True), ("v22.12.1", True), ("v24.0.0", True), ("v26.15.1", True)]
    + [("v20.18.9", False), ("v21.7.3", False), ("v22.11.0", False), ("", False)],
)
def test_node_version(start, monkeypatch, version, fine):
    monkeypatch.setattr(start.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=version))
    if fine:
        start.check_node("node")
    else:
        with pytest.raises(SystemExit, match="nodejs.org"):
            start.check_node("node")


def test_screen_packages_compared_with_lock(start):
    lock = start.FRONTEND / "package-lock.json"
    installed = start.FRONTEND / "node_modules/.package-lock.json"
    lock.write_text(
        '{"packages": {"": {}, "a": {"version": "1"}, "b": {"version": "2", "optional": true}}}'
    )
    assert not start.screen_installed()
    installed.write_text('{"packages": {"a": {"version": "1"}}}')
    assert start.screen_installed()
    installed.write_text('{"packages": {"a": {"version": "0"}}}')
    assert not start.screen_installed()


def test_address_of_a_running_service(start, home):
    note = start.BACKEND / "data/service.json"
    assert start.running() is None

    class Reply(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.server.body)

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Reply) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        sec_annual.record(note, {"url": url})
        server.body = b'{"status":"ok","mode":"live"}'
        assert start.running() == url
        server.body = b"another program"
        assert start.running() is None
        server.shutdown()
    assert start.running() is None


def test_missing_folder_tool_and_space(start, monkeypatch):
    start.check_folders()
    start.check_space()
    monkeypatch.setattr(start.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024**3))
    with pytest.raises(SystemExit, match="2GB"):
        start.check_space()
    (start.BACKEND / ".venv").mkdir()
    start.check_space()
    monkeypatch.setattr(start.shutil, "which", lambda _: None)
    monkeypatch.delenv("UV", raising=False)
    with pytest.raises(SystemExit, match="npm이 없습니다"):
        start.tool("npm", "https://nodejs.org")
    monkeypatch.setattr(start, "FRONTEND", start.FRONTEND / "none")
    with pytest.raises(SystemExit, match="쓰기 권한"):
        start.check_folders()
