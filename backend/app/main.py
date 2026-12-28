"""HTTP endpoints for news, company briefings and scoped questions."""

import re
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .ask import Answerer, AnswerUnavailable, QuestionService, UnknownEvent
from .briefings import UnsupportedTicker, list_briefings, list_companies
from .db import Database, InvalidSince
from .schemas import (
    AskRequest,
    Briefings,
    Company,
    CompanyAnswer,
    Error,
    Event,
    EventChanges,
    EventLists,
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

    questions = QuestionService(answerer)
    server = FastAPI(title="미국 경제 뉴스 관제실", lifespan=lifespan)
    server.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        expose_headers=[HISTORY_HEADER],
    )

    @server.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path == "/ask":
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
    def ask(body: AskRequest, request: Request, response: Response) -> CompanyAnswer | NewsAnswer:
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
    from .rngd import RngdClient, RngdSettings
    from .rngd_answer import RngdAnswerer

    db = Database()

    def answer(data):
        return RngdAnswerer(RngdClient(RngdSettings.load(), db=db, purpose="ask"))(data)

    return create_app(db, answerer=answer)


app = create_app()
