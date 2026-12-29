"""Independent RSS worker and opt-in, same-origin preview. Never started at import."""

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock, Timeout
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import rss_receipt
from .db import ROOT, Database, stamp, time_of
from .rss_poll import FeedPoller
from .rss_sources import SOURCES, Use, source_for
from .rss_store import Cache

LOCAL_FEEDS = frozenset({"cdw", "fed_bcreg", "insurance_journal", "claims_journal"})


class Service:
    def __init__(self, folder, *, enabled=frozenset(), clock=time_of, transport=None, translator=None):
        self.enabled = frozenset(k for k in SOURCES if source_for(k, Use.FETCH, enabled=enabled))
        self.cache = Cache(folder)
        self.clock = clock
        self.transport = transport
        self.failed = set()
        self.reports = {}
        self.translator = translator

    async def cycle(self, key):
        if not source_for(key, Use.FETCH, enabled=self.enabled):
            self.reports.pop(key, None)
            return "disabled"
        # Serialize only this publisher, including across simultaneous server processes.
        lock = FileLock(self.cache.path.parent / f"{key}.lock", timeout=0, thread_local=False)
        try:
            with lock:
                prior = await asyncio.to_thread(self.cache.reserve, key, self.clock())
                if prior is None:
                    return "waiting"
                feeds = []
                poller = FeedPoller(clock=self.clock, initial={key: prior}, inspect_feed=True)
                result = await poller.poll(
                    key, enabled=self.enabled, accept=feeds.append, transport=self.transport
                )
                # Check again after the await. Feed-only sources keep scheduler metadata only.
                if not source_for(key, Use.FETCH, enabled=self.enabled):
                    self.reports.pop(key, None)
                    return "disabled"
                store = source_for(key, Use.STORE_TITLE, enabled=self.enabled)
                items = feeds[0].items if feeds and store else ()
                now = self.clock()
                await asyncio.to_thread(self.cache.finish, key, prior, result, items, now)
                report = {
                    "checked_at": stamp(now),
                    "next_at": stamp(result.state.next_at) if result.state.next_at else None,
                    "status": result.status,
                    "http_status": result.http_status,
                    "error": result.state.error,
                    "rejected": result.rejected,
                    "counts": asdict(result.coverage) if result.coverage is not None else None,
                }
                report["outcome"] = rss_receipt.outcome(key, report)
                try:
                    report["cache"] = await asyncio.to_thread(
                        rss_receipt.record, self.cache, key, report, now
                    )
                except (OSError, ValueError, sqlite3.Error) as exc:
                    report["cache"] = None
                    logging.getLogger(__name__).warning(
                        "RSS %s receipt unavailable (%s, %s)",
                        key,
                        type(exc).__name__,
                        getattr(exc, "errno", None),
                    )
                self.reports[key] = report
                logging.getLogger(__name__).info("RSS %s %s", key, report)
                self.failed.discard(key)
                return result.status
        except Timeout:
            return "busy"
        except (ValueError, OSError, sqlite3.Error):
            self.reports.pop(key, None)
            self.failed.add(key)
            return "cache_error"

    def read(self):
        data = self.cache.snapshot(self.enabled, self.clock(), translator=self.translator)
        for source in data["sources"]:
            if source["key"] in self.failed:
                source["status"] = "failed"
        return data

    async def _loop(self, key):
        while True:
            try:
                await self.cycle(key)
            except (ArithmeticError, LookupError, RuntimeError, TypeError) as exc:
                # An unexpected vendor/parser error must not silently kill this task.
                # The persisted reservation still blocks immediate network retries.
                self.failed.add(key)
                self.reports.pop(key, None)
                logging.getLogger(__name__).error("RSS %s worker failed (%s)", key, type(exc).__name__)
            await asyncio.sleep(10)

    async def _translate(self):
        while True:
            try:
                await self.translator.run_one(self.cache, self.enabled, self.clock)
            except (OSError, sqlite3.Error):
                pass  # Publisher collection remains independent of optional translation.
            await asyncio.sleep(15)

    @asynccontextmanager
    async def running(self, app):
        tasks = [asyncio.create_task(self._loop(key)) for key in self.enabled]
        if self.enabled and self.translator and self.translator.approved:
            tasks.append(asyncio.create_task(self._translate()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def attach(app, service):
    router = APIRouter(lifespan=service.running)

    @router.get("/rss")
    def headlines(response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            return service.read()
        except (OSError, sqlite3.Error, ValueError):
            return JSONResponse({"detail": "보도 저장소를 읽을 수 없어요."}, status_code=503)

    app.include_router(router)
    return app


async def check_once():
    """One normal cycle, sharing local locks and cooldowns. Print no articles."""
    service = Service(ROOT / "data" / "rss-local", enabled=LOCAL_FEEDS)
    keys = sorted(service.enabled)
    statuses = await asyncio.gather(*(service.cycle(key) for key in keys), return_exceptions=True)
    return {
        key: service.reports.get(key, {"status": status if isinstance(status, str) else "worker_error"})
        for key, status in zip(keys, statuses, strict=True)
    }


def check_passed(reports):
    return set(reports) == LOCAL_FEEDS and all(
        rss_receipt.outcome(key, report) == "verified" and report.get("cache") is not None
        for key, report in reports.items()
    )


def attach_local(app):
    """Opt-in for local launch only. Cache failures must not stop the primary service."""
    try:
        service = Service(ROOT / "data" / "rss-local", enabled=LOCAL_FEEDS)
    except (OSError, sqlite3.Error):

        @app.get("/rss")
        def unavailable():
            return JSONResponse({"detail": "보도 저장소를 열 수 없어요."}, status_code=503)
    else:
        attach(app, service)


def preview():
    """Run with uvicorn --factory app.rss_service:preview on loopback only."""
    from .main import create_app

    folder = ROOT / "data" / "rss-preview"
    app = create_app(Database(folder / "official.sqlite3"))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    attach_local(app)
    app.mount("/", StaticFiles(directory=folder / "site", html=True))
    return app


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Run the local RSS worker once, respecting cooldowns.")
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    reports = asyncio.run(check_once())
    print(json.dumps(reports, indent=2))
    raise SystemExit(0 if check_passed(reports) else 2)
