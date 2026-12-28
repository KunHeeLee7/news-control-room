"""5.7-E: one GovInfo event and two real browser turns. No key/network by default."""

import argparse
import asyncio
import hashlib
import json
import socket
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import httpx
import uvicorn
from chromadb.errors import ChromaError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import company_knowledge as ck
from . import live55 as trial
from . import matches, rngd, rngd_answer
from .db import ROOT, Database, stamp
from .live55 import DIM, GENERATOR, LIMIT, MODEL, QUESTIONS, require
from .main import create_app

HOST = "127.0.0.1"
PORT = 8013
ORIGIN = f"http://{HOST}:{PORT}"
SITE = ROOT / "data" / "live57-ui"


def save(path, report):
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    draft.replace(path)


def browser_app(db, client, report, path, site):
    """Only the reviewed requests can reach generation. No API key in the UI."""
    saved = report["saved"]
    eid = saved["event_id"]
    pair = report["briefing"]["evidence"]
    rows = report["turns"] = []
    history = []
    busy = False
    deadline = monotonic() + 900

    def answer(data):
        n = len(rows) - 1
        rows[n]["history"] = len(data.history)
        require(data.question == QUESTIONS[n] and len(data.history) == n, "history")
        # The run limit counts whole replies, so the trial does not stream from the model.
        result = rngd_answer.RngdAnswerer(client)(replace(data, on_text=None))
        rows[n]["citations"] = list(result.citations) if result else []
        return result

    api = create_app(db, answerer=answer)

    @api.middleware("http")
    async def record(request, call_next):
        nonlocal busy
        if request.method != "POST":
            return await call_next(request)
        n = len(rows)
        if (
            request.url.path not in ("/ask", "/ask/stream")
            or request.headers.get("origin") != ORIGIN
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
            or monotonic() > deadline
        ):
            return JSONResponse({"detail": "실험 요청을 확인해 주세요."}, 403)
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"detail": "잘못된 입력입니다."}, 400)
        if busy or len(rows) != n or n != len(history) or n >= len(QUESTIONS):
            return JSONResponse({"detail": "이미 처리한 실험이거나 처리 중입니다."}, 409)
        expected = {"event_id": eid, "ticker": ck.TICKER, "question": QUESTIONS[n], "history": history}
        if body != expected:
            return JSONResponse({"detail": "이번 실험에서 정한 기업과 질문 순서를 확인해 주세요."}, 422)

        busy = True
        row = {"turn": n + 1, "utc": stamp(), "passed": False}
        rows.append(row)
        before = len(client.ids)
        try:
            res = await call_next(request)
            raw = b"".join([chunk async for chunk in res.body_iterator])
            status, result = res.status_code, None
            if status == 200:
                result = json.loads(raw.splitlines()[-1])
                if request.url.path == "/ask/stream":
                    status, result = result["status"], result.get("result")
            row["http"] = status
            if status == 200:
                row.update(
                    answer=result["answer"],
                    status=result["answer_status"],
                    event_id=result["event_id"],
                    revision=result["revision"],
                    ticker=result["ticker"],
                    same_pair=result["evidence"] == pair,
                )
                row["repeated"] = any(
                    row["answer"].split() == turn["answer"].split() for turn in history
                )
                row["passed"] = (
                    (row["event_id"], row["revision"], row["ticker"]) == (eid, 1, ck.TICKER)
                    and not row["repeated"]
                    and row["same_pair"]
                    and row["status"] == "answered"
                    and not row["answer"].startswith("[예시]")
                    and row.get("history") == n
                    and bool(row.get("citations"))
                    and len(client.ids) == before + 1
                )
                if row["passed"]:
                    history.append({"question": QUESTIONS[n], "answer": row["answer"]})
            return Response(raw, res.status_code, headers=dict(res.headers))
        finally:
            busy = False
            calls = report["calls"] = client.receipts()
            report["checks_passed"] = (
                len(history) == 2
                and 6 <= len(calls) <= LIMIT
                and all(c["outcome"] == "ok" for c in calls)
            )
            save(path, report)
            print(f"Turn {n + 1}: {row['passed']} | requests: {len(calls)}/{LIMIT}", flush=True)

    api.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST])
    api.mount("/", StaticFiles(directory=site, html=True))
    return api


async def serve(server, path):
    """Stop the session after 15 minutes or a local stop signal."""
    config = uvicorn.Config(server, host=HOST, port=PORT, log_level="warning", access_log=False)
    instance = uvicorn.Server(config)
    task = asyncio.create_task(instance.serve())
    until = monotonic() + 900
    while not task.done() and monotonic() < until and not path.with_suffix(".stop").exists():
        await asyncio.wait({task}, timeout=1)
    instance.should_exit = True
    await task


def run(base, live, report, path):
    data = base / "data"
    ck.DEMO_PATH = data / "filings" / "nvda.sqlite3"
    if not rngd.ENV_FILE.exists():
        rngd.ENV_FILE = base / ".env"
    require((data / "news.sqlite3").is_file(), "existing_ledger_required")
    with TemporaryDirectory(prefix="ncr57e-", dir=ROOT / "data", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        db, copy, parts = trial.prepare_index(folder, demo=False)
        with closing(trial.ObservedIndex(db, model=MODEL, dimension=DIM, folder=copy)) as index:
            report["index"] = trial.inspect_index(index, parts)
            require(not report["index"]["remaining"], "index_incomplete")
            if not live:
                return
            require((SITE / "index.html").is_file(), "missing_build")
            with socket.socket() as sock:
                sock.bind((HOST, PORT))
            print("Fetching GovInfo FR 2023-23055...", flush=True)
            article = trial.collect()
            report.update(
                collected_utc=stamp(),
                source_sha256=hashlib.sha256(
                    (article["title"] + "\n" + article["body"]).encode()
                ).hexdigest(),
            )
            cfg = trial.config(rngd.project_key())
            client = trial.MeasuredClient(cfg, Database(data / "news.sqlite3"))
            start = monotonic()
            try:
                trial.prepare_event(db, index, article, client, report)
                with TestClient(create_app(db)) as api:
                    trial.check_card(api, report["saved"], report["top5"], report)
                require(len(client.ids) <= LIMIT - 2, "question_budget")
            finally:
                report["analysis_ms"] = round((monotonic() - start) * 1000)
                report["calls"] = client.receipts()
        server = browser_app(db, client, report, path, SITE)
        report["ready_utc"] = stamp()
        save(path, report)
        print(f"Ready: {ORIGIN}/ | 2 questions within 15 min | Ctrl+C to stop", flush=True)
        asyncio.run(serve(server, path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ROOT)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    start = datetime.now(UTC)
    report = {
        "utc": start.isoformat(),
        "mode": "live" if args.run else "preflight",
        "model": GENERATOR,
        "embedding": MODEL,
        "dimension": DIM,
        "source": trial.URL,
        "filed_utc": trial.FILED,
        "match_prompt": matches.PROMPT_VERSION,
        "answer_prompt": rngd_answer.PROMPT_VERSION,
        "checks_passed": False,
    }
    directory = ROOT / "data"
    directory.mkdir(exist_ok=True)
    path = directory / f"live57-{start:%Y%m%dT%H%M%S%fZ}.json"
    try:
        run(args.base.resolve(), args.run, report, path)
    except KeyboardInterrupt:
        pass
    except (
        rngd.RngdError,
        RuntimeError,
        ValueError,
        OSError,
        EOFError,
        TypeError,
        LookupError,
        sqlite3.Error,
        ChromaError,
        httpx.HTTPError,
    ) as exc:
        # Never print keys, request bodies or arbitrary exception messages.
        report["error"] = str(exc) if isinstance(exc, trial.CheckFailed) else type(exc).__name__
        if isinstance(exc, rngd.RngdError):
            report["error"] = exc.code
    if args.run:
        save(path, report)
        print(path)
    print("Error: " + report["error"] if "error" in report else "Checks finished.")
    return int("error" in report or (args.run and not report["checks_passed"]))


if __name__ == "__main__":
    raise SystemExit(main())
