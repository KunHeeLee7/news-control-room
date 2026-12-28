"""Manual 5.7-D browser rehearsal. Run from backend with PYTHONPATH=. python tests/browser57.py."""

import argparse
import asyncio
import json
import logging
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn
from match_cases import publish, register
from test_briefings import save_result

from app import briefing_demo as bd
from app import company_knowledge as ck
from app.main import create_app
from app.seed_demo import seed


def prepare(folder):
    db = seed(folder / "fixture.sqlite3")
    with db.transaction(write=True) as c:
        c.execute("UPDATE events SET verification='conflict' WHERE id='fed'")
        original = [row[0] for row in c.execute("SELECT id FROM events")]
    register(db)
    for name in ["cars", "wait", "empty", "down"]:
        register(db, name, name + "-doc")
    publish(db, 1)
    save_result(db)
    save_result(db, ("rule", 1, "cars"), "direct", "cars-doc")
    for name in ["cars", "chip", "empty"]:
        for eid in original:
            save_result(db, (eid, 1, name), "unrelated")
    save_result(db, ("rule", 1, "empty"), "unrelated")
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT INTO event_companies(event_id,revision,company_id,state) "
            "SELECT id,revision,'down','failed' FROM events"
        )
    return db


def update(db):
    publish(db, 2, action="update")
    save_result(db, ("rule", 2, "chip"))
    save_result(db, ("rule", 2, "cars"), "direct", "cars-doc")
    save_result(db, ("rule", 2, "empty"), "unrelated")
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT INTO event_companies(event_id,revision,company_id,state) "
            "VALUES ('rule',2,'down','failed')"
        )


def trace(app, port):
    """Observe real responses. Never record question text, headers or news bodies."""

    @app.middleware("http")
    async def record(request, call_next):
        path = request.url.path
        info = [str(port), request.method, path, str(request.query_params)]
        slow = False
        if request.method == "POST" and path in ("/ask", "/ask/stream"):
            body = await request.json()
            info.extend([body.get("ticker"), "history", len(body.get("history", []))])
            slow = body.get("ticker") == "CHIP"
        res = await call_next(request)
        raw = b"".join([part async for part in res.body_iterator])

        async def replay():
            yield raw

        res.body_iterator = replay()
        info.extend([res.status_code, res.headers.get("access-control-allow-origin")])
        kind = res.headers.get("content-type", "")
        if res.status_code == 200 and ("application/json" in kind or "ndjson" in kind):
            obj = json.loads(raw.splitlines()[-1] if "ndjson" in kind else raw)
            if path == "/ask/stream":
                obj = obj.get("result")
            if isinstance(obj, dict):
                for key in ("checked_at", "analysis_status", "answer_status", "revision", "event_id"):
                    if key in obj:
                        info.append([key, obj[key]])
                if "major" in obj and isinstance(obj["major"], list):
                    info.append(["major", [e["id"] for e in obj["major"]]])
                for card in obj.get("items", []):
                    for match in card["matches"]:
                        info.append([card["event_id"], card["revision"], match["ticker"], pair(match)])
                if obj.get("evidence"):
                    info.append(pair(obj))
        if slow:
            print("CHIP delay 18s", flush=True)
            await asyncio.sleep(18)
        message = datetime.now().isoformat(timespec="milliseconds") + " " + json.dumps(info)
        logging.getLogger(__name__).info(message)
        print(message, flush=True)
        return res

    return app


def pair(item):
    event, filing = item["evidence"]
    return [event["article_id"], filing["document_id"], filing["document_version"], filing["part_id"]]


@contextmanager
def running(app, port):
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    )
    worker = threading.Thread(target=server.run, daemon=True)
    worker.start()
    try:
        for _ in range(100):
            if server.started:
                break
            if not worker.is_alive():
                raise RuntimeError(f"Port {port} unavailable")
            time.sleep(0.05)
        if not server.started:
            raise RuntimeError("Startup timeout")
        yield
    finally:
        server.should_exit = True
        worker.join(22)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "folder", type=Path, help="Private test directory with site/ containing static builds"
    )
    parser.add_argument("--filings", type=Path, help="Directory containing nvda.sqlite3.filings")
    args = parser.parse_args()
    work = args.folder.resolve()
    logging.basicConfig(
        filename=work / "requests.log", format="%(message)s", level=logging.INFO, encoding="utf8"
    )
    site = work / "site"
    if not (site / "index.html").is_file():
        parser.error("Build the frontend first")
    if args.filings:
        ck.DEMO_PATH = args.filings.resolve() / "nvda.sqlite3"
    with tempfile.TemporaryDirectory(dir=work, ignore_cleanup_errors=True) as tmp, ExitStack() as stack:
        folder = Path(tmp)
        db = prepare(folder)
        synth = trace(create_app(db), 8011)
        idx = stack.enter_context(bd.session(folder))
        stack.enter_context(running(trace(bd.server(idx), 8012), 8012))
        web = stack.enter_context(
            ThreadingHTTPServer(
                ("127.0.0.1", 5173), partial(SimpleHTTPRequestHandler, directory=str(site))
            )
        )
        threading.Thread(target=web.serve_forever, daemon=True).start()
        stack.callback(web.shutdown)
        active = stack.enter_context(ExitStack())
        online = changed = False
        for _ in range(86400):
            if (work / "stop").exists():
                break
            if not changed and (work / "revision2").exists():
                update(db)
                changed = True
                print("revision 2 ready", flush=True)
            if online and (work / "pause").exists():
                active.close()
                online = False
                print("8011 offline", flush=True)
            elif not online and not (work / "pause").exists():
                active.enter_context(running(synth, 8011))
                online = True
                print(
                    "Ready: http://127.0.0.1:5173/ and http://127.0.0.1:5173/nvda/  (Ctrl+C to stop)",
                    flush=True,
                )
            time.sleep(0.25)


if __name__ == "__main__":
    main()
