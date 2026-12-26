"""Read-only HTTP endpoints for the general news feed."""

import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .db import Database
from .schemas import Error, Event, Health

NOT_FOUND = "해당 소식을 찾을 수 없어요."
DB_ERROR = "뉴스를 불러올 수 없어요. 잠시 후 다시 시도해 주세요."


def create_app(
    db: Database | None = None,
    *,
    demo: bool = False,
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

    server = FastAPI(title="미국 경제 뉴스 관제실", lifespan=lifespan)
    server.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET"],
    )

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

    @server.get("/events/{id}", responses={404: {"model": Error}, **errors})
    def get_event(id: str, request: Request) -> Event:
        data = request.app.state.db.load_event(id)
        if data is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        return Event.model_validate(data)

    return server


def create_demo_app() -> FastAPI:
    return create_app(demo=True)


app = create_app()
