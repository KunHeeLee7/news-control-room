"""HTTP endpoints for news, company briefings and scoped questions."""

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from .ask import Answerer, AnswerUnavailable, QuestionService, UnknownEvent
from .briefings import UnsupportedTicker, list_briefings, list_companies
from .db import Database, InvalidSince, stamp, time_of
from .schemas import (
    AskRequest,
    Briefings,
    Company,
    CompanyAnswer,
    Error,
    Event,
    EventChanges,
    EventLists,
    FirmAnswer,
    Health,
    NewsAnswer,
    VersionedEvent,
)

# Match the server cursor without silently dropping precision or accepting a naive time.
CURSOR = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
BAD_SINCE = "since에 서버가 보낸 checked_at 시각을 그대로 넣어 주세요."
NOT_FOUND = "해당 소식을 찾을 수 없어요."
HISTORY_HEADER = "X-Chat-History"
DB_ERROR = "뉴스를 불러올 수 없어요. 잠시 후 다시 시도해 주세요."


def create_app(
    db: Database | None = None,
    *,
    demo: bool = False,
    answerer: Answerer | None = None,
    retriever=None,
    general=None,
    filing_probe: Callable[[], bool] | None = None,
) -> FastAPI:
    """Open the live database only on startup. The demo uses an isolated snapshot."""
    if demo and db is not None:
        raise ValueError("Choose either a supplied database or a temporary demo")

    @asynccontextmanager
    async def lifespan(server: FastAPI):
        if demo:
            from .seed_demo import seed

            with TemporaryDirectory(prefix="news-demo-") as folder:
                server.state.db = seed(Path(folder) / "demo.sqlite3")
                yield
        else:
            server.state.db = db if db is not None else Database()
            yield

    questions = QuestionService(answerer, retriever, general)
    server = FastAPI(title="미국 경제 뉴스 관제실", lifespan=lifespan)
    server.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        expose_headers=[HISTORY_HEADER],
    )

    @server.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path in ("/ask", "/ask/stream"):
            # FastAPI's default validation detail can echo the entire submitted conversation.
            return JSONResponse(
                status_code=422, content={"detail": "질문과 사건·기업, 대화 형식을 확인해 주세요."}
            )
        return await request_validation_exception_handler(request, exc)

    @server.exception_handler(sqlite3.Error)
    async def database_error(request: Request, exc: sqlite3.Error):
        return JSONResponse(status_code=503, content={"detail": DB_ERROR})

    @server.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        return JSONResponse(status_code=500, content={"detail": "요청을 처리하지 못했어요."})

    errors = {503: {"model": Error}, 500: {"model": Error}}

    @server.get("/health", responses=errors)
    def health(request: Request) -> Health:
        database = request.app.state.db
        database.check_feed()
        result = Health(mode="demo" if database.demo else "live")
        # Optional, local readiness signal only. The feed never depends on this service.
        if filing_probe is not None:
            try:
                result.filing_search = "ready" if filing_probe() else "unavailable"
            except (OSError, RuntimeError, sqlite3.Error):
                result.filing_search = "unavailable"
        return result

    @server.post("/ask", responses={404: {"model": Error}, 422: {"model": Error}, **errors})
    def ask(
        body: AskRequest, request: Request, response: Response
    ) -> CompanyAnswer | FirmAnswer | NewsAnswer:
        response.headers["Cache-Control"] = "no-store"

        def reset_history():
            response.headers[HISTORY_HEADER] = "reset"

        try:
            return questions.answer(request.app.state.db, body, on_reset=reset_history)
        except UnknownEvent as exc:
            raise HTTPException(404, detail=NOT_FOUND) from exc
        except UnsupportedTicker as exc:
            raise HTTPException(422, detail="지원하지 않는 티커예요.") from exc
        except AnswerUnavailable as exc:
            raise HTTPException(503, detail=str(exc), headers=dict(response.headers)) from exc

    @server.post("/ask/stream", responses={422: {"model": Error}})
    def ask_stream(body: AskRequest, request: Request) -> StreamingResponse:
        """The same question, one JSON object per line: the answer so far, then the /ask result.

        The status is already sent when the answer fails, so the last line carries its own.
        """
        db = request.app.state.db
        lines = SimpleQueue()

        def work():
            reset = False

            def on_reset():
                nonlocal reset
                reset = True

            try:
                result = questions.answer(
                    db, body, on_reset=on_reset, on_text=lambda text: lines.put({"text": text})
                )
                last = {"status": 200, "result": result.model_dump(mode="json")}
            except UnknownEvent:
                last = {"status": 404, "detail": NOT_FOUND}
            except UnsupportedTicker:
                last = {"status": 422, "detail": "지원하지 않는 티커예요."}
            except AnswerUnavailable as exc:
                last = {"status": 503, "detail": str(exc)}
            except sqlite3.Error:
                last = {"status": 503, "detail": DB_ERROR}
            except Exception:  # noqa: BLE001 - The reader waits for a last line.
                last = {"status": 500, "detail": "요청을 처리하지 못했어요."}
            lines.put(last | {"history_reset": reset})

        def send():
            # The answer keeps going if the reader leaves, just as /ask does.
            Thread(target=work, daemon=True).start()
            while True:
                line = lines.get()
                yield json.dumps(line, ensure_ascii=False) + "\n"
                if "status" in line:
                    return

        return StreamingResponse(
            send(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @server.get("/companies", responses=errors)
    def companies(request: Request, response: Response) -> list[Company]:
        response.headers["Cache-Control"] = "no-store"
        return list_companies(request.app.state.db)

    @server.get("/briefings", responses=errors)
    def briefings(
        request: Request,
        response: Response,
        tickers: Annotated[
            list[str] | None, Query(description="관심 기업 코드. 쉼표로 구분하거나 반복합니다.")
        ] = None,
    ) -> Briefings:
        response.headers["Cache-Control"] = "no-store"
        try:
            return list_briefings(request.app.state.db, tickers or [])
        except UnsupportedTicker as exc:
            raise HTTPException(
                status_code=422,
                detail=[
                    {
                        "loc": ["query", "tickers"],
                        "msg": "지원하지 않는 티커예요.",
                        "type": "value_error",
                    }
                ],
            ) from exc

    @server.get("/events", responses=errors)
    def list_events(request: Request, response: Response) -> EventLists:
        response.headers["Cache-Control"] = "no-store"
        return EventLists.model_validate(request.app.state.db.load_lists())

    # Register the fixed path before the catch-all event ID.
    @server.get("/events/new", responses=errors)
    def new_events(
        request: Request,
        response: Response,
        since: str = Query(
            description="직전 응답의 checked_at. 시간대와 소수점 이하 자릿수를 유지합니다."
        ),
    ) -> EventChanges:
        if len(request.query_params.getlist("since")) != 1 or not CURSOR.fullmatch(since):
            raise HTTPException(status_code=422, detail=BAD_SINCE)
        try:
            data = request.app.state.db.changes_since(since)
        except InvalidSince as exc:
            raise HTTPException(status_code=422, detail=BAD_SINCE) from exc
        response.headers["Cache-Control"] = "no-store"
        return EventChanges.model_validate(data)

    @server.get("/events/{id}", responses={404: {"model": Error}, **errors})
    def get_event(id: str, request: Request, include_revision: bool = False) -> VersionedEvent | Event:
        db = request.app.state.db
        data = db.load_event(id, include_revision=True) if include_revision else db.load_event(id)
        if data is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        return (VersionedEvent if include_revision else Event).model_validate(data)

    return server


def create_demo_app() -> FastAPI:
    return create_app(demo=True)


def create_rngd_app() -> FastAPI:
    """Opt in explicitly. Configuration failures affect questions only."""
    from .annual_setup import DIM, MODEL
    from .budgets import remaining
    from .passages import Retriever
    from .rngd import RngdClient, RngdSettings
    from .rngd_answer import RngdAnswerer

    db = Database()

    def client():
        return RngdClient(RngdSettings.load(), db=db, purpose="ask")

    def answer(data):
        return RngdAnswerer(client())(data)

    def finder():
        # Search must leave time for the answer inside the browser's limit.
        cfg = RngdSettings.load()
        return RngdClient(
            replace(cfg, timeout=min(cfg.timeout, 15), max_retries=0), db=db, purpose="ask"
        )

    def room():
        cfg = RngdSettings.load()
        start, end = (stamp(at) for at in cfg.window(time_of()))
        with db.transaction() as c:
            return remaining(c, cfg.quota_scope, start, end, cfg.daily_limit, "ask")

    retriever = Retriever(
        embed=lambda text: finder().embed(text),
        embed_batch=lambda texts: finder().embed_batch(texts),
        model=MODEL,
        dimension=DIM,
        room=room,
    )

    def general(data):
        return RngdAnswerer(client()).general(data)

    return create_app(db, answerer=answer, retriever=retriever, general=general)


app = create_app()
