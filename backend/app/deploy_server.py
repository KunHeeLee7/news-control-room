"""Run the API and its news worker without a terminal. The screen is hosted elsewhere.

Settings come only from the environment. The desktop launcher in launch.py stays unchanged.
"""

import os
import re
import signal
import socket
import sys
import threading
from functools import partial

import uvicorn
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

from . import annual_setup, launch, news_loop, rngd, sec_annual
from .launch import Stop, say
from .main import HISTORY_HEADER, create_rngd_app
from .service_status import look

# max_model_len of Gemma 4 in the RNGD model list, 2026-12-28. A token covers at least one byte,
# so a request with no more bytes than this always fits.
CONTEXT_TOKENS = 152_439
TOO_LONG = "질문과 앞 대화가 너무 길어요. 새 대화로 질문해 주세요."


def names(key, pattern):
    """The API is public, so a wildcard or a typing mistake must stop the start."""
    values = [v.strip() for v in os.environ.get(key, "").split(",") if v.strip()]
    if not all(re.fullmatch(pattern, v) for v in values):
        raise Stop(f"{key} 값이 맞지 않습니다.", "정확한 주소를 쉼표로 구분해 적으세요.")
    return values


def settings():
    """Never ask, and never create a settings file."""
    for key in ("RNGD_API_KEY", sec_annual.CONTACT):
        if not os.environ.get(key, "").strip():
            raise Stop(f"{key} 설정이 없습니다.", "서버의 환경 설정에 넣고 다시 켜세요.")
    contact = os.environ[sec_annual.CONTACT].strip()
    if not re.fullmatch(sec_annual.EMAIL, contact):
        raise Stop(f"{sec_annual.CONTACT} 형식이 맞지 않습니다.", "이메일 주소를 확인하세요.")
    try:
        launch.use_gemma()
        launch.check_saved_key()
        cfg = annual_setup.live_settings()
    except (rngd.RngdError, sec_annual.Problem) as exc:
        raise Stop(
            f"RNGD 설정이 맞지 않습니다. ({exc})", "RNGD_로 시작하는 설정을 확인하세요."
        ) from None
    # Questions read these without defaults.
    os.environ.update(
        RNGD_BASE_URL=cfg.base_url,
        RNGD_EMBEDDING_MODEL=cfg.embedding_model,
        RNGD_EMBEDDING_DIM=str(cfg.dimension),
        RNGD_TIMEOUT_SECONDS=str(cfg.timeout),
    )
    return contact


class ContextLimit:
    """Refuse a request that may not fit the model's context window, before reading all of it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > CONTEXT_TOKENS:
                reply = JSONResponse({"detail": TOO_LONG}, 413, {"Cache-Control": "no-store"})
                return await reply(scope, receive, send)
        whole = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return whole.pop() if whole else await receive()

        await self.app(scope, replay, send)


RSS_SCREEN = "https://news-control-room.vercel.app"


def service_app(hosts, origins):
    app = create_rngd_app()
    if RSS_SCREEN in origins and os.environ.get("DEPLOY_RSS") != "0":
        from .rss_service import attach_web

        attach_web(app, RSS_SCREEN)

    # The status check in service_status also reads "/", where the desktop version has its screen.
    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "news-control-room"}

    app.add_middleware(ContextLimit)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[launch.HOST, "localhost", *hosts])
    # Outermost, so the screen can also read a refusal.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        expose_headers=[HISTORY_HEADER],
    )
    return app


def open_port(host, port):
    """A fixed public address needs a fixed port. Never move to the next one."""
    with socket.socket() as probe:
        probe.settimeout(1)
        used = probe.connect_ex((launch.HOST, port)) == 0
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        if used:
            raise OSError
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise Stop(
            f"{host}의 {port}번 포트를 쓸 수 없습니다.", "이 포트를 쓰는 프로그램을 끄세요."
        ) from None
    return sock


def serve(db, ready, app, sock):
    url = f"http://{launch.HOST}:{sock.getsockname()[1]}"
    server = uvicorn.Server(
        uvicorn.Config(
            app, log_level="warning", access_log=False, proxy_headers=False, timeout_graceful_shutdown=5
        )
    )
    worker, stop = launch.Worker(), threading.Event()
    view = partial(look, db, worker, ready, url)
    side = threading.Thread(target=launch.watch, args=(stop, server, worker, view, url), daemon=True)
    asked = False
    try:
        side.start()
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        asked = True
    finally:
        # A second signal must not leave the worker behind.
        for name in launch.STOPS:
            signal.signal(name, signal.SIG_IGN)
        stop.set()
        side.join()
        worker.stop()
        launch.RUNNING.unlink(missing_ok=True)
    if not asked:
        raise Stop("서버가 멈췄습니다.", "바로 위에 나온 오류를 확인하고 다시 켜세요.")
    say("모두 껐습니다.")


def run():
    for name in launch.STOPS:
        signal.signal(name, signal.default_int_handler)
    if hasattr(signal, "SIGHUP"):
        # Closing the terminal must not end a server.
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    if sys.stdin is None:
        # launch.watch asks whether this is a terminal.
        sys.stdin = open(os.devnull)  # noqa: SIM115 - kept for the life of the process
    hosts = names("DEPLOY_HOSTS", r"[a-z0-9-]+(\.[a-z0-9-]+)+")
    origins = names(
        "DEPLOY_ORIGINS", r"https://[a-z0-9-]+(\.[a-z0-9-]+)+|http://(localhost|127\.0\.0\.1):\d+"
    )
    port = os.environ.get("DEPLOY_PORT", str(launch.PORT))
    if not re.fullmatch(r"[0-9]{4,5}", port) or not 1024 <= int(port) <= 65000:
        raise Stop("DEPLOY_PORT 값이 맞지 않습니다.", "1024에서 65000 사이의 번호를 적으세요.")
    launch.place()
    try:
        with (
            news_loop.exclusive(launch.HOME / "launcher"),
            open_port(os.environ.get("DEPLOY_BIND", launch.HOST), int(port)) as sock,
        ):
            contact = settings()
            db = launch.open_data()
            with news_loop.exclusive(launch.LIVE):
                ready = launch.filings(db, contact)
            say(f"{ready}개 기업의 공시를 검색할 수 있습니다.")
            serve(db, ready, service_app(hosts, origins), sock)
    except sec_annual.Problem as exc:
        if str(exc) != "worker_locked":
            raise
        raise Stop("이미 실행 중입니다.", "먼저 켠 서버를 끄고 다시 켜세요.") from None


def main():
    try:
        run()
    except KeyboardInterrupt:
        say("준비 중에 멈췄습니다. 다시 켜면 이어서 합니다.")
        return 130
    except Stop as exc:
        say(f"멈췄습니다. {exc}\n해결 방법: {exc.how}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
