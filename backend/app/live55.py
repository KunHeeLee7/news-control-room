"""5.5: one archived government release. No network or key access by default."""

import argparse
import hashlib
import html
import json
import re
import shutil
import sqlite3
import sys
import warnings
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import httpx
from chromadb.errors import ChromaError
from fastapi.testclient import TestClient

from . import company_knowledge as ck
from . import matches, rngd_answer
from .briefing_demo import register
from .db import LIVE, Database, stamp, time_of
from .filing_index import FilingIndex
from .main import create_app
from .pipeline import NewsWorker, SourceScope
from .rngd import RngdClient, RngdError, RngdSettings
from .rngd_answer import RngdAnswerer
from .rngd_experiment import DIM, GENERATOR, MODEL, inspect_index

URL = "https://www.govinfo.gov/content/pkg/FR-2023-10-25/html/2023-23055.htm"
FILED = "2023-10-18T12:45:00Z"  # 08:45 EDT. Federal Register issue date is October 25.
ENDPOINT = "https://endpoint.access.furiosa.dev/v1"
LIMIT = 8
QUESTIONS = (
    "이번 미국 수출 통제 규정 변경이 엔비디아와 왜 관련이 있어?",
    "그럼 앞선 공시에 나온 제품이나 수출 관련 위험은 구체적으로 뭐였어?",
)


class CheckFailed(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise CheckFailed(reason)


def collect(transport=None):
    """Fetch exactly one official document, without model credentials or redirects."""
    with (
        httpx.Client(
            transport=transport, timeout=25, follow_redirects=False, trust_env=False
        ) as session,
        session.stream("GET", URL) as response,
    ):
        require(response.status_code == 200, f"source_http_{response.status_code}")
        require("text/html" in response.headers.get("content-type", "").lower(), "source_type")
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            require(len(data) <= 2_000_000, "source_size")
    text = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", data.decode("utf-8"))).split())
    require(
        "[FR Doc No: 2023-23055]" in text
        and "[FR Doc. 2023-23055 Filed 10-18-23; 8:45 am]" in text
        and "October 25, 2023" in text,
        "source_identity",
    )
    title = re.search(
        r"RIN 0694-AI94 (Implementation of Additional Export Controls:.{1,220}?Corrections) "
        r"AGENCY: Bureau of Industry and Security, Department of Commerce\.",
        text,
    )
    summary = re.search(r"SUMMARY: (.{100,3500}?) DATES:", text)
    require(title and summary, "source_sections")
    # Keep the new rule's description, excluding the introductory history of the 2022 rule.
    parts = summary[1].partition("This Advanced Computing/")
    body = parts[1] + parts[2]
    require("advanced computing" in body and "China" in body and len(body) >= 600, "source_summary")
    return {"url": URL, "publisher": "BIS", "published_at": FILED, "title": title[1], "body": body}


class MeasuredClient(RngdClient):
    """Bound this run in addition to the existing shared quota reservation."""

    limit = LIMIT

    def __init__(self, settings, ledger, transport=None):
        super().__init__(replace(settings, max_retries=0), db=ledger, transport=transport)
        self.ids = []

    def _reserve(self, task, model, attempt):
        if len(self.ids) >= self.limit:
            raise RngdError("run_limit")
        request_id = super()._reserve(task, model, attempt)
        self.ids.append(request_id)
        return request_id

    def receipts(self):
        with self._db.transaction() as c:
            return [
                dict(
                    c.execute(
                        """SELECT request_id,task,outcome,elapsed_ms,error_code FROM model_calls
                   WHERE request_id=?""",
                        (rid,),
                    ).fetchone()
                )
                for rid in self.ids
            ]


class ObservedIndex(FilingIndex):
    def search(self, *args, **kwargs):
        hits = super().search(*args, **kwargs)
        self.top5 = [p.part_id for p in hits]
        return hits


def no_filing(db, event_id, cfg):
    """Remove evidence only in a throwaway clone. No inference permitted in this control."""
    control = Database(db.path.with_name("missing.sqlite3"), demo=True)
    with db.transaction() as src, closing(control._connect()) as dst:
        src.backup(dst)
    with control.transaction(write=True) as c:
        for table in ("match_evidence", "event_companies", "company_documents"):
            c.execute(f"DELETE FROM {table}")
    worker = NewsWorker(control, replace(cfg, daily_limit=0), company_ids=[ck.COMPANY])
    state = worker.run_once()
    with TestClient(create_app(control)) as api:
        feed = api.get("/events").raise_for_status().json()
        body = {"event_id": event_id, "ticker": ck.TICKER, "question": QUESTIONS[0]}
        reply = api.post("/ask", json=body).raise_for_status().json()
        cards = api.get("/briefings?tickers=NVDA").raise_for_status().json()["items"]
    with control.transaction() as c:
        calls = c.execute("SELECT count(*) FROM model_calls").fetchone()[0]
    return {
        "waiting_for_filing": bool(
            state
            and state["companies"] == {ck.COMPANY: "pending"}
            and worker.waiting() == {(event_id, state["revision"], ck.COMPANY): "missing_filing"}
            and worker.filings_ready() is None
        ),
        "feed_kept": any(card["id"] == event_id for card in feed["past"]),
        "no_briefing": not cards,
        "abstained": reply["answer_status"] == "insufficient_evidence" and not reply["evidence"],
        "no_calls": calls == 0,
    }


def check_card(api, saved, top5, report):
    eid = saved["event_id"]
    card = api.get(f"/events/{eid}").raise_for_status().json()
    report["card"] = {k: card[k] for k in ("id", "title_ko", "summary_ko", "importance", "published_at")}
    require(card["id"] == eid and time_of(card["published_at"]) == time_of(FILED), "event")
    items = api.get("/briefings?tickers=NVDA").raise_for_status().json()["items"]
    require(len(items) == 1 and len(items[0]["matches"]) == 1, "briefing_count")
    match = items[0]["matches"][0]
    pair = match["evidence"]
    report["briefing"] = match
    require(
        (items[0]["event_id"], items[0]["revision"]) == (eid, saved["revision"])
        and match["ticker"] == ck.TICKER
        and match["relation"] == "indirect"
        and len(pair) == 2
        and [e["url"] for e in pair] == [URL, ck.URL]
        and pair[0]["article_id"] == saved["article_id"]
        and pair[1]["document_id"] == ck.DOC_ID
        and pair[1]["document_version"] == 1
        and pair[1]["part_id"] in top5
        and time_of(ck.ACCEPTED) < time_of(FILED),
        "briefing_evidence",
    )
    return pair


def questions(db, client, saved, top5, report):
    eid = saved["event_id"]
    history, rows = [], []
    report["questions"] = rows

    def answer(data):
        rows[-1]["history"] = len(data.history)
        result = RngdAnswerer(client)(data)
        rows[-1]["citations"] = list(result.citations) if result else []
        return result

    with TestClient(create_app(db, answerer=answer)) as api:
        pair = check_card(api, saved, top5, report)
        for n, question in enumerate(QUESTIONS):
            row = {"turn": n + 1}
            rows.append(row)
            response = api.post(
                "/ask",
                json={
                    "event_id": eid,
                    "ticker": ck.TICKER,
                    "question": question,
                    "history": history,
                },
            )
            row["http"] = response.status_code
            result = response.raise_for_status().json()
            row.update(
                answer=result["answer"],
                status=result["answer_status"],
                same_pair=result["evidence"] == pair,
            )
            require(
                (result["event_id"], result["revision"], result["ticker"]) == (eid, 1, ck.TICKER)
                and row["status"] == "answered"
                and row["same_pair"]
                and row.get("history") == n
                and sorted(row.get("citations", [])) == [1, 2],
                f"question_{n + 1}",
            )
            history.append({"question": question, "answer": result["answer"]})


def prepare_event(db, index, article, client, report):
    source = db.source("BIS", "official", URL, 1)
    worker = NewsWorker(
        db,
        client.settings,
        company_ids=[ck.COMPANY],
        index=index,
        sources={source: SourceScope("US", "BIS")},
    )
    # The isolated news DB must not get a separate daily model allowance.
    worker.client = client
    inserted = db.save_batch(source, [article])
    require(len(inserted["new"]) == 1 and not inserted["changed"], "insert")
    saved = report["saved"] = worker.run_once()
    report["top5"] = getattr(index, "top5", [])
    require(
        saved
        and saved["state"] == "done"
        and saved["action"] == "create"
        and saved["revision"] == 1
        and saved["article_id"] == inserted["new"][0],
        "processing",
    )
    before = len(client.ids)
    replay = db.save_batch(source, [article])
    idle = worker.run_once()
    with db.transaction() as c:
        counts = {
            name: c.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            for name in ("articles", "events", "event_versions", "event_companies")
        }
        require(
            not c.execute("PRAGMA foreign_key_check").fetchall()
            and c.execute("PRAGMA integrity_check").fetchone()[0] == "ok",
            "integrity",
        )
    report["replay"] = {"counts": counts, "extra_calls": len(client.ids) - before, "idle": idle is None}
    require(
        replay == {"new": [], "changed": []}
        and idle is None
        and len(client.ids) == before
        and set(counts.values()) == {1},
        "duplicate",
    )
    report["missing"] = no_filing(db, saved["event_id"], client.settings)
    require(all(report["missing"].values()), "missing_control")
    require(len(report["top5"]) == len(set(report["top5"])) == 5, "retrieval")


def exercise(db, index, article, client, report):
    prepare_event(db, index, article, client, report)
    questions(db, client, report["saved"], report["top5"], report)


def config(key):
    cfg = RngdSettings.load(api_key=key)
    require(
        (cfg.base_url, cfg.model, cfg.embedding_model, cfg.dimension)
        == (ENDPOINT, GENERATOR, MODEL, DIM),
        "configuration",
    )
    return cfg


def prepare_index(folder, *, demo=True):
    db = Database(folder / "trial.sqlite3", demo=demo)
    register(db)
    parts = ck.load_version(db, 1)
    require(len(parts) == 289, "corpus")
    source = ck.DEMO_PATH.parent / "rngd25.chroma"
    require((source / "chroma.sqlite3").is_file(), "index_missing")
    copy = shutil.copytree(source, folder / "index")
    config("preflight-not-a-credential")
    return db, copy, parts


def run(folder, live, report):
    db, copy, parts = prepare_index(folder)
    with closing(ObservedIndex(db, model=MODEL, dimension=DIM, folder=copy)) as index:
        report["index"] = inspect_index(index, parts)
        require(not report["index"]["remaining"], "index_incomplete")
        if not live:
            return
        print("Fetching GovInfo FR 2023-23055...", flush=True)
        article = collect()
        report.update(
            collected_utc=stamp(),
            source_sha256=hashlib.sha256(
                (article["title"] + "\n" + article["body"]).encode()
            ).hexdigest(),
        )
        require(sys.stdin.isatty(), "interactive_terminal_required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            cfg = config(getpass("RNGD project key: "))
        client = MeasuredClient(cfg, Database(LIVE))
        started = monotonic()
        try:
            exercise(db, index, article, client, report)
        finally:
            report["server_ms"] = round((monotonic() - started) * 1000)
            report["calls"] = client.receipts()
        require(
            6 <= len(client.ids) <= LIMIT and all(c["outcome"] == "ok" for c in report["calls"]),
            "receipts",
        )
        report["checks_passed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Collect one document and use up to 8 RNGD calls"
    )
    args = parser.parse_args()
    start = datetime.now(UTC)
    timer = monotonic()
    report = {
        "utc": start.isoformat(),
        "mode": "live" if args.run else "preflight",
        "model": GENERATOR,
        "embedding": MODEL,
        "dimension": DIM,
        "source": URL,
        "filed_utc": FILED,
        "checks_passed": False,
        "match_prompt": matches.PROMPT_VERSION,
        "answer_prompt": rngd_answer.PROMPT_VERSION,
    }
    root = ck.DEMO_PATH.parent
    try:
        with TemporaryDirectory(prefix="live55-", dir=root) as folder:
            run(Path(folder), args.run, report)
    except (
        CheckFailed,
        RngdError,
        OSError,
        EOFError,
        GetPassWarning,
        sqlite3.Error,
        ChromaError,
        httpx.HTTPError,
        ValueError,
        LookupError,
        RuntimeError,
        TypeError,
    ) as exc:
        # Never print response bodies, credentials, raw source text or exception messages.
        report["error"] = (
            exc.code
            if isinstance(exc, RngdError)
            else (str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__)
        )
    report["elapsed_ms_including_input"] = round((monotonic() - timer) * 1000)
    if args.run:
        path = root / f"live55-{start:%Y%m%dT%H%M%S%fZ}.json"
        with path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        print(path)
    print("Error: " + report["error"] if "error" in report else "Checks finished.")
    return int("error" in report or (args.run and not report["checks_passed"]))


if __name__ == "__main__":
    raise SystemExit(main())
