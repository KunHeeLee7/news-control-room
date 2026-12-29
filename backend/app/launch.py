"""Prepare and run the whole service from one terminal. The root start.py installs, then calls this.

This process serves the API and the built screen on one address. The news worker is its only child.
"""

import argparse
import io
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import warnings
from contextlib import closing, redirect_stdout, suppress
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from getpass import GetPassWarning
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

import httpx
import uvicorn
from chromadb.errors import ChromaError
from dotenv import dotenv_values, set_key
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import annual_setup, news_loop, project_key, rngd, sec_annual, service_snapshot, snapshots
from . import storage_policy as storage
from .annual_setup import DIM, GENERATOR, MODEL
from .db import LIVE, ROOT, Database, stamp, time_of
from .filing_index import FilingIndex, IndexUnavailable
from .index_repair import inspect
from .main import create_rngd_app
from .sec_wait import MINUTES, STOP, read_wait
from .service_status import CURRENT, clock, look, settling, show
from .vectors import default_folder

HOST = "127.0.0.1"
PORT = 8321
PAUSE = 5
# This process looks every few seconds. A longer hole means the computer slept.
NAP = timedelta(minutes=1)
SITE = ROOT.parent / "frontend" / "dist"
HOME = LIVE.parent
RUNNING = HOME / "service.json"
# Ctrl+C, a normal end from the system, and a closed terminal window. Windows has no SIGHUP.
STOPS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)]
STAGES = {"saved": "공시 받기", "registered": "문단 나누기", "indexed": "검색 준비"}
WORKER_STOPS = {
    "worker_locked": "다른 창에서 켠 작업자가 있습니다. 그 창을 끄면 이어서 켭니다.",
    "storage_stop": "저장 공간이 512MB보다 적습니다. 공간을 비우면 이어서 켭니다.",
}


class Stop(Exception):
    """One step failed. Say what happened and what to do next."""

    def __init__(self, why, how):
        super().__init__(why)
        self.how = how


def say(text=""):
    # The window can be closed first. The cleanup must still run to its end.
    with suppress(OSError):
        print(text, flush=True)


# 3단계 키와 이메일


def use_gemma():
    """Replace a different generation model for this run. The settings file stays as it is."""
    values = dotenv_values(rngd.ENV_FILE, interpolate=False, encoding="utf-8-sig")
    chosen = (os.environ.get("RNGD_MODEL", values.get("RNGD_MODEL")) or "").strip()
    os.environ["RNGD_MODEL"] = GENERATOR
    if chosen and chosen != GENERATOR:
        say(f"  설정에 다른 모델({chosen})이 적혀 있어 Gemma 4로 바꿔 실행합니다.")


def away(exc):
    """No connection, or a busy server. It says nothing about the key."""
    return exc.code in ("timeout", "connection_error") or (exc.status or 0) >= 429


def check_key(settings):
    """The model list needs a valid key and uses no analysis call."""
    try:
        found = rngd.RngdClient(replace(settings, timeout=10)).check_models()
    except rngd.RngdError as exc:
        if exc.status in (401, 403):
            raise Stop("서버가 이 RNGD 키를 받아 주지 않습니다.", "키를 다시 확인하세요.") from None
        raise
    if not all(found):
        raise Stop(
            "이 키로는 필요한 모델을 쓸 수 없습니다.",
            "Gemma 4와 Qwen3 임베딩을 쓸 수 있는 키인지 확인하세요.",
        )


def check_saved_key():
    try:
        check_key(annual_setup.live_settings())
    except Stop as exc:
        if os.environ.get("RNGD_API_KEY"):
            exc.how = "환경변수 RNGD_API_KEY에 넣은 키를 고치고 다시 실행하세요."
        else:
            exc.how = (
                f"{rngd.ENV_FILE} 파일에서 RNGD_API_KEY= 뒤의 값을 지우고 다시 실행하면 새로 묻습니다."
            )
        raise
    except rngd.RngdError as exc:
        if not away(exc):
            raise
        say("  RNGD에 연결하지 못했습니다. 저장된 카드는 볼 수 있고, 분석은 연결되면 이어집니다.")


def ask_key():
    say("  RNGD 키가 필요합니다. 이 PC의 backend/.env에만 저장합니다.")
    prompt = "  키를 붙여 넣고 Enter를 누르세요(입력한 글자는 보이지 않습니다): "
    for left in (2, 1, 0):
        try:
            with redirect_stdout(io.StringIO()):
                project_key.configure(prompt, check_key)
            return
        except Stop as exc:
            if not left:
                raise
            say(f"  {exc} 다시 입력해 주세요.")
        except rngd.RngdError as exc:
            if exc.code == "cancelled":
                raise Stop("키를 입력하지 않았습니다.", "키를 준비한 뒤 다시 실행하세요.") from None
            if away(exc):
                raise Stop(
                    "키가 맞는지 확인하지 못해 저장하지 않았습니다.",
                    f"인터넷 연결을 확인하고 다시 실행하세요. ({exc})",
                ) from None
            if exc.code != "invalid_key" or not left:
                raise
            say("  키에 쓸 수 없는 글자가 있습니다. 다시 입력해 주세요.")


def ask_contact():
    say("  SEC(미국 증권거래위원회)는 공시를 자동으로 받는 프로그램에 연락 이메일을 적게 합니다.")
    say("  공시를 받을 때 SEC에만 보내고, 이 PC의 backend/.env에만 저장합니다.")
    while not re.fullmatch(sec_annual.EMAIL, contact := input("  이메일: ").strip()):
        say("  이메일 형식이 아닙니다. 다시 입력해 주세요.")
    set_key(os.fspath(rngd.ENV_FILE), sec_annual.CONTACT, contact, quote_mode="always")
    return contact


def settings():
    """Ask only for what is missing. Never print, log or pass a typed value on a command line."""
    project_key.prepare()
    try:
        saved = rngd.project_key(required=False)
        use_gemma()
        if saved:
            check_saved_key()
        else:
            ask_key()
        cfg = annual_setup.live_settings()
    except (rngd.RngdError, sec_annual.Problem) as exc:
        raise Stop(
            f"RNGD 설정이 맞지 않습니다. ({exc})",
            f"{rngd.ENV_FILE} 파일을 같은 폴더의 .env.example과 비교하세요.",
        ) from None
    # Questions read the same settings without defaults. Fill in what a short file leaves out.
    os.environ.update(
        RNGD_BASE_URL=cfg.base_url,
        RNGD_EMBEDDING_MODEL=cfg.embedding_model,
        RNGD_EMBEDDING_DIM=str(cfg.dimension),
        RNGD_TIMEOUT_SECONDS=str(cfg.timeout),
    )
    contact = sec_annual.saved_contact()
    return contact if re.fullmatch(sec_annual.EMAIL, contact) else ask_contact()


# 4단계 저장된 자료


def place():
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        with TemporaryFile(dir=HOME):
            pass
    except OSError:
        raise Stop(
            "자료를 저장할 폴더에 쓸 수 없습니다.", f"{HOME} 폴더의 쓰기 권한을 확인하세요."
        ) from None
    guide = (
        "backend/README.md의 '6.5-C 서비스 백업과 복원'을 따르세요. 표시 파일을 지워서 넘기지 마세요."
    )
    with warnings.catch_warnings(record=True) as low:
        warnings.simplefilter("always")
        try:
            storage.check_space(HOME)
            storage.check_usage(LIVE)
        except storage.StorageFull:
            raise Stop("저장 공간이 512MB보다 적습니다.", "공간을 비우고 다시 실행하세요.") from None
        except storage.UsageBlocked as exc:
            if str(exc) == "backup_is_not_a_service":
                raise Stop("이 폴더의 자료는 보관용 백업입니다.", guide) from None
            raise Stop(
                "백업에서 되살린 자료라 그동안 쓴 호출 수를 먼저 확인해야 합니다.", guide
            ) from None
    if low:
        say("  저장 공간이 2GB보다 적습니다. 512MB보다 적어지면 멈춥니다.")


def keep_copy(db, version):
    """Choose the scope before copying. Never downgrade a failed full backup to SQLite only."""
    step = "백업 준비"
    try:
        with db.transaction() as c:
            full = service_snapshot.needs_full_backup(HOME, c, version)
        # Keep the staging path ASCII on Windows, beside the relocated Chroma index.
        folder = default_folder(LIVE).parent / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"v{version}-{time_of():%Y%m%dT%H%M%S%fZ}"
        if not full:
            step = "뉴스 백업"
            target = target.with_name(target.name + "-news")
            storage.check_space(folder, required=LIVE.stat().st_size)
            with TemporaryDirectory(dir=folder) as tmp:
                staged = Path(tmp) / "snapshot"
                staged.mkdir()
                snapshots.copy_verified(LIVE, staged / LIVE.name)
                service_snapshot.publish(staged, target)
            return target
        step = "전체 백업"
        receipt = service_snapshot.backup_locked(HOME, target)
        step = "시험 복원"
        with TemporaryDirectory(dir=folder) as tmp:
            service_snapshot.restore(target, Path(tmp) / "restored", receipt["sha256"])
        return target
    except (
        ValueError,
        LookupError,
        sqlite3.Error,
        OSError,
        ChromaError,
        IndexUnavailable,
        TypeError,
    ) as exc:
        how = "원본을 그대로 두고 공시·색인 파일과 폴더 권한을 확인한 뒤 다시 실행하세요."
        if isinstance(exc, storage.StorageFull):
            how = "백업과 시험 복원에 필요한 저장 공간을 확보한 뒤 다시 실행하세요."
        raise Stop(f"{step} 실패로 DB 전환을 중단했습니다. ({type(exc).__name__})", how) from exc


def open_data():
    """Create, open or upgrade. Never change a file that this program does not recognize."""
    try:
        db = Database(LIVE)
        with db.transaction() as c:
            version = snapshots.validate(c, demo=False)
        if version < snapshots.LATEST_VERSION:
            say("  예전 자료를 새 형식으로 바꾸기 전에 사본을 만듭니다.")
            with news_loop.exclusive(LIVE):
                target = keep_copy(db, version)
                db.upgrade()
            say(f"  바꿨습니다. 바꾸기 전 사본: {target}")
    except sqlite3.OperationalError as exc:
        raise Stop(
            f"저장된 뉴스 파일을 쓸 수 없습니다. ({exc})",
            "이 자료를 쓰는 다른 프로그램을 끄고 다시 실행하세요.",
        ) from None
    except (ValueError, sqlite3.DatabaseError):
        raise Stop(
            "저장된 뉴스 파일이 손상됐거나 이 프로그램의 파일이 아닙니다. 그대로 두었습니다.",
            f"{LIVE} 파일을 다른 폴더로 옮긴 뒤 다시 실행하면 새로 시작합니다.",
        ) from None
    return db


# 5단계 공시


class Progress(io.TextIOBase):
    """The setup tools print one line per company. Show them as one counter per stage."""

    def __init__(self, out):
        self.out, self.buffer, self.done = out, "", {}

    def write(self, text):
        *lines, self.buffer = (self.buffer + text).split("\n")
        for words in map(str.split, lines):
            if len(words) > 1 and words[0] in sec_annual.COMPANIES and words[1] in STAGES:
                done = self.done.setdefault(words[1], set())
                done.add(words[0])
                every = len(sec_annual.COMPANIES)
                end = "\r" if self.out.isatty() and len(done) < every else "\n"
                print(f"  {STAGES[words[1]]} {len(done)}/{every}", end=end, file=self.out, flush=True)
        return len(text)


def ready_companies(db):
    """Compare every registered paragraph with its stored vector. No network and no model call."""
    try:
        with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index:
            rows = inspect(index, maintain=True)
    except (ChromaError, IndexUnavailable, ValueError, OSError) as exc:
        folder = default_folder(LIVE).with_suffix(".knowledge.chroma")
        raise Stop(
            f"공시 검색 자료를 열 수 없습니다. 그대로 두었습니다. ({type(exc).__name__})",
            f"{folder} 폴더의 이름을 바꾸고 다시 실행하면 새로 만듭니다.",
        ) from None
    broken = {row["company"] for row in rows if row["state"] != "ready"}
    for row in rows:
        name = row["company"].upper()
        if row.get("issue") == "paragraphs":
            say(f"  {name} 공시 문단을 확인할 수 없습니다. 등록한 원문을 확인합니다.")
        if row.get("issue") == "checksums":
            say(f"  {name} 색인 검증값을 확인할 수 없습니다. 검증된 백업을 확인하세요.")
        if row.get("receipt_restored"):
            say(f"  {name} 색인 검증값을 보관 사본에서 복구했습니다.")
    return {row["company"] for row in rows if row["company"].upper() in sec_annual.COMPANIES} - broken


def advice(report, keys):
    """Codes come from our own tools, never from a response body."""
    codes = [report["companies"].get(key, {}).get("status", "") for key in keys]
    fine = ("", "saved", "registered", "verified", "not_requested")
    code = next((c for c in [*codes, report.get("error", "")] if c not in fine), "원인 미확인")
    if "quota" in code:
        return "오늘 쓸 수 있는 준비용 호출을 다 썼습니다. 내일 다시 실행하면 이어서 합니다."
    if code in STOP:
        message = "SEC가 요청을 받아 주지 않았습니다."
        try:
            wait = read_wait(HOME / "annual/sec-wait.json")
            if wait is None:
                return f"{message} 최소 {MINUTES}분 대기하며 SEC가 더 길게 지정하면 그때까지 기다립니다."
            until = wait[1]
            if until <= time_of():
                return f"{message} 대기 시간이 지났습니다. 다시 실행할 수 있습니다."
            # Never invite a retry before a fractional-second deadline.
            if until.microsecond:
                until = until.replace(microsecond=0) + timedelta(seconds=1)
            local = until.astimezone()
        except (ValueError, OSError, OverflowError):
            return f"{message} SEC 대기 기록을 확인할 수 없습니다. 담당자에게 알려 주세요."
        return f"{message} 이 PC 시각 {local:%Y-%m-%d %H:%M:%S} 이후 다시 실행할 수 있습니다."
    if any(word in code for word in ("Connect", "Timeout", "Network", "timeout", "connection_error")):
        return "인터넷 연결을 확인하고 다시 실행하세요. 받은 데까지 이어서 합니다."
    return f"다시 실행하면 이어서 합니다. ({code})"


def downloaded(db=None):
    refs = annual_setup.anchors(db) if db is not None else {}
    return not sec_annual.source_issues(HOME / "annual/sec", refs)


def filings(db, contact):
    """Build only what is missing. A complete set never contacts SEC or the model."""
    total = len(sec_annual.COMPANIES)
    before = ready_companies(db)
    local = downloaded(db)
    if len(before) == total and local:
        return total
    if not local and before:
        issues = sec_annual.source_issues(HOME / "annual/sec", annual_setup.anchors(db))
        labels = {
            "manifest_missing_or_invalid": "목록 누락·오류",
            "raw_missing": "원문 누락",
            "raw_changed": "원문 불일치",
            "raw_unreadable": "원문 읽기 실패",
            "download_incomplete": "다운로드 미완료",
        }
        say("  SEC 재확인 " + ", ".join(f"{k}({labels[v]})" for k, v in issues.items()))
    say("  공시를 준비합니다. 처음에는 2분쯤 걸리고, 중간에 꺼도 다음에 이어서 합니다.")
    try:
        with redirect_stdout(Progress(sys.stdout)):
            mode = "index" if local else "run"
            report = annual_setup.setup(mode, service=True, contact=contact)
    except (sec_annual.Problem, rngd.RngdError, httpx.HTTPError, OSError) as exc:
        report = {"error": str(exc) or type(exc).__name__, "companies": {}}
    ready = ready_companies(db)
    if ready and not downloaded(db):
        say(
            "  기존 공시 검색은 유지합니다. SEC 갱신 자료와 전체 백업 준비가 미완료입니다. 다시 시도합니다."
        )
    keys = [key for key in sec_annual.COMPANIES if key.lower() not in ready]
    if not ready:
        raise Stop("공시를 준비하지 못했습니다.", advice(report, keys))
    if keys:
        say("  전체 백업에 필요한 공시·색인 검증이 끝나지 않았습니다.")
        names = ", ".join(sec_annual.NAMES[key][0] for key in keys)
        say(f"  {names} 공시는 아직 준비하지 못했습니다. {advice(report, keys)}")
    return total - len(keys)


# 6단계 서버와 작업자


class Screen(StaticFiles):
    """Always revalidate, so a rebuilt screen never leaves a stale page behind."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def service_app():
    app = create_rngd_app()
    if os.environ.get("VITE_NCR_RSS") == "1":
        from .rss_service import attach_local

        attach_local(app)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])
    app.mount("/", Screen(directory=SITE, html=True))
    return app


def open_port(first):
    """Use the next free port when another program already has the first one."""
    for port in range(first, first + 10):
        # A program on every address may still let us bind this one. Ask before taking its place.
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex((HOST, port)) == 0:
                continue
        sock = socket.socket()
        option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
        sock.setsockopt(socket.SOL_SOCKET, option, 1)
        try:
            sock.bind((HOST, port))
        except OSError:
            sock.close()
            continue
        if port != first:
            say(f"  {first}번 포트는 다른 프로그램이 쓰고 있어 {port}번으로 엽니다.")
        return sock, port
    raise Stop(
        f"{first}~{first + 9}번 포트를 모두 쓸 수 없습니다.",
        "uv run start.py --port 9321처럼 다른 번호를 적으세요.",
    )


class Worker:
    """The only child. Closing its input asks it to stop, so it also ends when this process is killed."""

    command = (sys.executable, "-m", "app.launch", "--worker")

    def __init__(self):
        self.process = self.log = None
        self.failures = 0
        self.why = ""
        self.began = self.since = stamp()
        self.started = self.retry_at = time.monotonic()

    def start(self):
        if self.process:
            self.process.stdin.close()
        folder = HOME / "diagnostics"
        folder.mkdir(exist_ok=True)
        self.log = folder / f"worker-{date.today()}.log"
        self.began = self.since = stamp()
        self.started = time.monotonic()
        # Ctrl+C reaches only this process. The worker is then asked to stop in order.
        own = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        with self.log.open("ab") as out:
            self.process = subprocess.Popen(
                self.command,
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=subprocess.STDOUT,
                env=os.environ | {"PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"},
                **own,
            )
        self.retry_at = None

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def woke(self):
        """What it did before a sleep says nothing about now. Judge it by its next round."""
        self.since, self.started = stamp(), time.monotonic()

    def keep(self):
        """Start it, and restart after an unexpected end. Wait longer each time it ends quickly."""
        now = time.monotonic()
        if self.alive():
            return
        if self.retry_at is None:
            self.failures = self.failures + 1 if now - self.started < 600 else 1
            self.retry_at = now + min(300, 5 * 4 ** (self.failures - 1))
            last = self.log.read_text(encoding="utf-8", errors="replace").strip().rpartition("\n")[2]
            known = [text for code, text in WORKER_STOPS.items() if code in last]
            self.why = known[0] if known else f"오류로 멈춰 다시 켭니다. 기록: {self.log}"
        elif now >= self.retry_at:
            self.start()

    def stop(self):
        if self.process is None:
            return
        self.process.stdin.close()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def end_with_launcher():
    """Wait for the closed pipe, interrupt the main thread, and never outlive the launcher for long."""
    while os.read(0, 1):
        pass
    if os.name == "nt":
        signal.raise_signal(signal.SIGINT)
    else:
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
    time.sleep(15)
    os._exit(1)


def run_worker():
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        threading.Thread(target=end_with_launcher, daemon=True).start()
        return news_loop.cli(["--service", "--sync", "--daily"])
    except KeyboardInterrupt:
        return 0


def on_enter(view):
    # Read the raw terminal. A buffered read would block the interpreter from closing.
    while os.read(0, 1024):
        with suppress(OSError, ValueError, KeyError, sqlite3.Error):
            show(view())


def watch(stop, server, worker, view, url):
    """Runs beside the server. A failed read only delays the next look."""
    while not server.started:
        if stop.wait(0.1):
            return
    sec_annual.record(RUNNING, {"url": url})
    say(f"\n화면 주소: {url}\n끄려면 이 창에서 Ctrl+C를 누르세요.")
    say("뉴스와 공시를 확인하고 있습니다. 1~3분 뒤 상태를 알려 드립니다.")
    asks = sys.stdin.isatty()
    if asks:
        threading.Thread(target=on_enter, args=(view,), daemon=True).start()
    seen = {}
    looked = time_of()
    while True:
        before, looked = looked, time_of()
        with suppress(OSError, ValueError, KeyError, sqlite3.Error):
            if looked - before > NAP:
                say(
                    f"\n[{clock(looked)}] {clock(before)}부터 멈춰 있었습니다. 그동안 나온 발표를 확인합니다."
                )
                worker.woke()
                seen = {}
            worker.keep()
            if not settling(worker):
                parts = view()
                if not seen:
                    show(parts)
                    say("바뀌는 것이 있으면 알려 드립니다." + " Enter를 누르면 다시 보여 줍니다." * asks)
                for name, (state, text) in parts.items():
                    # While the index is partial, SEC can recover or fail independently.
                    detail = name == CURRENT or (name == "공시" and state == "부분")
                    notice = (state, text) if detail else state
                    if seen.get(name, notice) != notice:
                        say(f"[{clock(stamp())}] {name}: {text}")
                    seen[name] = notice
        if stop.wait(PAUSE):
            return


def serve(db, ready, port):
    if not (SITE / "index.html").is_file():
        raise Stop("화면 파일이 없습니다.", "맨 위 폴더에서 uv run start.py로 실행하세요.")
    sock, port = open_port(port)
    url = f"http://{HOST}:{port}"
    config = uvicorn.Config(
        service_app(), log_level="warning", access_log=False, timeout_graceful_shutdown=5
    )
    server, worker, stop = uvicorn.Server(config), Worker(), threading.Event()
    view = partial(look, db, worker, ready, url)
    side = threading.Thread(target=watch, args=(stop, server, worker, view, url), daemon=True)
    asked = False
    try:
        side.start()
        # Uvicorn repeats a caught signal after it closes, so each one reaches the cleanup below.
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        asked = True
    finally:
        # A second Ctrl+C must not leave the worker behind.
        for name in STOPS:
            signal.signal(name, signal.SIG_IGN)
        say("\n끄는 중입니다. 하던 분석을 멈추느라 몇 초 걸립니다.")
        stop.set()
        side.join()
        worker.stop()
        sock.close()
        RUNNING.unlink(missing_ok=True)
    if not asked:
        raise Stop("서버가 멈췄습니다.", "바로 위에 나온 오류를 확인하고 다시 실행하세요.")
    say("모두 껐습니다. 다시 켜려면 uv run start.py를 실행하세요.")


def launch(port):
    # A shell can start a background job with Ctrl+C ignored. Each of these means an orderly stop.
    for name in STOPS:
        signal.signal(name, signal.default_int_handler)
    place()
    try:
        with news_loop.exclusive(HOME / "launcher"):
            say("[3/6] 키와 이메일 확인")
            contact = settings()
            say("[4/6] 저장된 자료 확인")
            db = open_data()
            say("[5/6] 공시 확인")
            with news_loop.exclusive(LIVE):
                ready = filings(db, contact)
            say(f"  {ready}개 기업의 공시를 검색할 수 있습니다.")
            say("[6/6] 서버와 작업자 켜기")
            serve(db, ready, port)
    except sec_annual.Problem as exc:
        if str(exc) != "worker_locked":
            raise
        raise Stop(
            "이미 실행 중입니다.", "먼저 켠 창을 쓰거나, 그 창에서 Ctrl+C로 끄고 다시 실행하세요."
        ) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return run_worker()
    try:
        launch(args.port)
    except KeyboardInterrupt:
        say("\n중단했습니다. 다시 실행하면 이어서 합니다.")
        return 130
    except (EOFError, GetPassWarning):
        say("\n멈췄습니다. 입력을 받을 수 없습니다.\n해결 방법: 터미널을 열어 직접 실행하세요.")
        return 1
    except Stop as exc:
        say(f"\n멈췄습니다. {exc}\n해결 방법: {exc.how}")
        return 1
    except Exception:  # noqa: BLE001 - last resort, the full traceback stays visible
        traceback.print_exc()
        say("\n멈췄습니다. 예상하지 못한 오류입니다.")
        say("해결 방법: 다시 실행해 보고, 같은 오류가 나오면 위 내용을 팀에 알려 주세요.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
