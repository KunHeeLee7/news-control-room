"""Offline replay of a burst through SQLite, Chroma, the worker and FastAPI."""

import argparse
import hashlib
import json
import math
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, nullcontext
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Event

import httpx
from fastapi.testclient import TestClient

from . import classify, news_loop
from . import company_knowledge as ck
from .annual_setup import DIM, GENERATOR, MODEL
from .db import Database, stamp, time_of
from .filing_index import FilingIndex
from .main import create_app
from .rngd import RngdSettings
from .rngd_answer import RngdAnswerer
from .sec_annual import NAMES, record

TICKERS = tuple(NAMES)
COMPANIES = tuple(t.lower() for t in TICKERS)
VECTOR = [1.0] + [0.0] * (DIM - 1)
CFG = RngdSettings(
    "https://offline.invalid/v1", "offline-placeholder", GENERATOR, MODEL, DIM, 10, max_retries=0
)
JOBS = 4


def require(ok, message):
    if not ok:
        raise ValueError(message)


def stats(values):
    xs = sorted(values)
    require(bool(xs), "missing samples")
    return {
        "n": len(xs),
        "median_ms": round((xs[(len(xs) - 1) // 2] + xs[len(xs) // 2]) / 2, 2),
        "p95_ms": xs[math.ceil(len(xs) * 0.95) - 1],
        "max_ms": xs[-1],
    }


def setup(db):
    with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index:
        for ticker in TICKERS:
            cid = ticker.lower()
            doc = "sample-" + cid
            ko, en, _ = NAMES[ticker]
            data = ck._encode(
                (
                    ("Item 1", f"{ticker} supplies equipment."),
                    ("Item 1A", f"{ticker} supplies export markets."),
                )
            )
            digest = hashlib.sha256(data).hexdigest()
            ck._store(ck._snapshot(db, digest), data)
            with db.transaction(True) as c:
                c.execute("INSERT INTO companies VALUES(?,?,?,?,'[]')", (cid, ticker, ko, en))
                c.execute(
                    "INSERT INTO company_documents VALUES(?,1,?,?,?,?)",
                    (doc, cid, f"https://example.org/{cid}", "2020-01-01T00:00:00Z", digest),
                )
            index.index_version(cid, doc, 1, embed=lambda _: VECTOR)
    return db.source("Test releases", "official", "https://example.org/releases", 1)


def articles(n, at):
    return [
        {
            "url": f"https://example.org/release/{i}",
            "title": f"{TICKERS[i % 10]} equipment agreement {i}",
            "publisher": "Test releases",
            "published_at": at,
            "body": f"{TICKERS[i % 10]} signed contract {i}. " + "Equipment shipments. " * 40,
        }
        for i in range(n)
    ]


def model(request):
    if request.url.path.endswith("/embeddings"):
        return httpx.Response(200, json={"data": [{"embedding": VECTOR}]})
    messages = json.loads(request.content)["messages"]
    system = messages[0]["content"]
    query = messages[-1]["content"]
    if system.startswith(classify.LABEL):
        out = {"us_economy": True, "type": "발표", "topic": "없음", "period": "없음"}
    elif system.startswith(classify.SAME):
        out = {"event": 0, "relation": "신규"}
    elif len(messages) == 1 and '"question"' in query:
        time.sleep(0.04)
        ticker = json.loads(query.splitlines()[-1])["ticker"]
        out = {"answer": f"{ticker} 기업의 장비 공급 계약입니다.", "citations": [1, 2]}
    elif '"source"' in query and '"action"' in query:
        t = json.loads(query)["source"]["title"].split()[0]
        out = {
            "title_ko": f"{t} 장비 공급 계약 발표",
            "summary_ko": f"{t} 기업이 장비 공급 계약을 체결했습니다.",
            "key_label": "대상",
            "key_value": "장비",
            "why_ko": "장비 공급이 예정됐습니다.",
            "good_ko": "확인 필요",
            "worry_ko": "확인 필요",
            "importance": 4,
            "importance_reason": "공급 조건이 바뀝니다.",
        }
    else:
        obj = json.loads(query.splitlines()[-1])
        direct = obj["title_ko"].startswith(obj["ticker"] + " ")
        out = {
            "relation": "direct" if direct else "unrelated",
            "candidate_numbers": [1] if direct else [],
            "reason_ko": "계약의 당사자입니다." if direct else "해당 계약의 당사자가 아닙니다.",
            "unknown_ko": "실제 영향은 확인되지 않았습니다.",
            "link": "",
            "news_span": "",
            "filing_span": "",
        }
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(out)}}]})


class Store(Database):
    def claim_next(self, *args, **kwargs):
        job = super().claim_next(*args, **kwargs)
        if job:
            aid = job["article_id"]
            self.rows[aid]["claim"] = self.elapsed()
            self.launch(len(self.order))
            self.order.append(aid)
        return job

    def apply_result(self, article_id, *args, **kwargs):
        result = super().apply_result(article_id, *args, **kwargs)
        self.rows[article_id].update(card=self.elapsed(), event=result["event_id"])
        return result


class Replay:
    def __init__(self, db, source, items):
        self.db = db
        self.source = source
        self.items = items
        self.count = 0

    def submit(self, **kwargs):
        self.count += 1
        added = self.db.save_batch(self.source, self.items)
        if self.count == 1:
            saved = self.db.elapsed()
            require(len(added["new"]) == len(self.items), "ingestion")
            self.db.rows = {
                a: {"article": a, "ticker": TICKERS[i % 10], "stored": saved}
                for i, a in enumerate(added["new"])
            }
        else:
            require(not added["new"] and not added["changed"], "duplicate poll")
        return {}


def question(api, target, wave, elapsed):
    body = {
        "event_id": target["event"],
        "ticker": target["ticker"],
        "question": "이 기업은 어떤 계약을 맺었어?",
    }
    start = elapsed()
    response = api.post("/ask", json=body)
    end = elapsed()
    obj = response.json()
    ok = response.status_code == 200 and obj["answer_status"] == "answered" and obj["revision"] == 1
    if ok:
        article, filing = obj["evidence"]
        ok = (
            target["ticker"] + " 기업의 장비 공급 계약입니다." in obj["answer"]
            and article["article_id"] == target["article"]
            and filing["document_id"] == "sample-" + target["ticker"].lower()
        )
    return {
        "wave": wave,
        "article": target["article"],
        "ticker": target["ticker"],
        "start": start,
        "end": end,
        "ms": round(end - start, 2),
        "http": response.status_code,
        "ok": ok,
    }


def observe(api, done, elapsed, since):
    general = {}
    personal = {}
    while True:
        final = done.is_set()
        change = api.get("/events/new", params={"since": since})
        change.raise_for_status()
        obj = change.json()
        since = obj["checked_at"]
        for event in obj["events"]:
            general.setdefault(event["id"], elapsed())
        feed = api.get("/briefings", params={"tickers": ",".join(TICKERS)})
        feed.raise_for_status()
        for card in feed.json()["items"]:
            (match,) = card["matches"]
            personal.setdefault(
                card["event_id"], (elapsed(), match["ticker"], match["evidence"][0]["article_id"])
            )
        if final:
            return general, personal
        done.wait(0.2)


def replay(folder, n, concurrent, published):
    folder.mkdir()
    db = Store(folder / "news.sqlite3", demo=True)
    source = setup(db)
    inputs = articles(n, published)
    feeds = Replay(db, source, inputs)
    auto = news_loop.Meter(CFG, db, 2000, httpx.MockTransport(model), purpose="auto")
    # Both questions of a wave and the worker meet here, so they overlap at any machine speed.
    meet = Barrier(3, timeout=30)

    def answer(request):
        if not request.url.path.endswith("/embeddings"):
            meet.wait()
        return model(request)

    ask = news_loop.Meter(CFG, db, 20, httpx.MockTransport(answer), purpose="ask")
    server = create_app(db, answerer=RngdAnswerer(ask))
    done = Event()
    pending = []
    triggers = [2 + (n - 3) * i // 4 for i in range(5)]
    db.order = []
    with ExitStack() as stack:
        reader = stack.enter_context(TestClient(server))
        clients = [stack.enter_context(TestClient(server)) for _ in range(2)]
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=3))

        def launch(i):
            if concurrent and i in triggers:
                for client, aid in zip(clients, db.order[:2], strict=True):
                    pending.append(pool.submit(question, client, db.rows[aid], i, db.elapsed))
                meet.wait()

        db.launch = launch
        since = reader.get("/events").json()["checked_at"]
        start = time.perf_counter()
        db.elapsed = lambda: round((time.perf_counter() - start) * 1000, 2)
        origin = time_of()
        observer = pool.submit(observe, reader, done, db.elapsed, since)
        try:
            worker = news_loop.run(
                db,
                auto,
                COMPANIES,
                rounds=math.ceil(n / JOBS),
                jobs=JOBS,
                interval=60,
                output=folder / "worker.json",
                feeds_factory=lambda *a, **kw: nullcontext(feeds),
            )
            drained = db.elapsed()
        finally:
            done.set()
        general, personal = observer.result()
        questions = [future.result() for future in pending]
        fresh = reader.get("/events").json()["fresh"]
    feeds.submit()
    rows = list(db.rows.values())
    with db.transaction() as c:
        result = dict(c.execute("select state,count(*) from articles group by state"))
        attempts = c.execute("select sum(tries-1) from articles").fetchone()[0]
        events = c.execute("select count(*) from event_versions").fetchone()[0]
        matches = dict(
            c.execute(
                "select coalesce(relation,state),count(*) from event_companies group by coalesce(relation,state)"
            )
        )
        times = dict(c.execute("select event_id,max(judged_at) from event_companies group by event_id"))
        outcomes = dict(c.execute("select outcome,count(*) from model_calls group by outcome"))
        require(
            not c.execute("pragma foreign_key_check").fetchall()
            and c.execute("pragma integrity_check").fetchone()[0] == "ok",
            "db integrity",
        )
    actions = Counter(
        x.get("action", x["state"]) for batch in worker["cycles"] for x in batch["processed"]
    )
    require(
        result == {"done": n} and actions == {"create": n} and events == n and attempts == 0,
        ("actions", result, actions, attempts),
    )
    require(
        matches == {"direct": n, "unrelated": 9 * n},
        ("companies", matches, worker["cycles"][0]["diagnostics"][:2]),
    )
    require(len(general) == len(personal) == len(fresh) == n, "API omissions")
    require({entry["id"] for entry in fresh} == set(general), "general feed")
    for row in rows:
        eid = row["event"]
        row["decided"] = round((time_of(times[eid]) - origin).total_seconds() * 1000, 2)
        row["general"] = general[eid]
        row["personal"], ticker, aid = personal[eid]
        require((ticker, aid) == (row["ticker"], row["article"]), "crossed briefing")
        row["wait"] = round(row["claim"] - row["stored"], 2)
    require(
        len(questions) == (10 if concurrent else 0) and all(q["ok"] for q in questions),
        "invalid answers",
    )
    for a, b in zip(questions[::2], questions[1::2], strict=True):
        require(
            a["ticker"] != b["ticker"]
            and max(a["start"], b["start"]) < min(a["end"], b["end"], max(r["decided"] for r in rows)),
            "questions did not overlap",
        )
    require(
        outcomes == {"ok": len(auto.ids) + len(ask.ids)} and len(ask.ids) == len(questions), "ledger"
    )
    metrics = {
        k: stats([r[k] for r in rows])
        for k in ("stored", "wait", "card", "decided", "general", "personal")
    }
    if concurrent:
        metrics["ask"] = stats([q["ms"] for q in questions])
    cap = (10 + n * 2) * 1000
    passed = (
        rows[0]["stored"] <= 10000
        and drained <= cap
        and max(r["decided"] for r in rows) <= cap
        and all(metrics[k]["p95_ms"] <= cap for k in ("general", "personal"))
        and (not concurrent or metrics["ask"]["p95_ms"] <= 2000)
    )
    return {
        "n": n,
        "concurrent": concurrent,
        "mode": "synthetic",
        "started": stamp(origin),
        "published": published,
        "actions": dict(actions),
        "retries": attempts,
        "matches": matches,
        "peak": len(rows),
        "remaining": [x["articles"].get("pending", 0) for x in worker["cycles"]],
        "polls": sum(x["poll"] for x in worker["cycles"]),
        "sample": hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(),
        "drain_ms": drained,
        "rate": round(n * 1000 / drained, 2),
        "auto": len(auto.ids),
        "ask": len(ask.ids),
        "metrics": metrics,
        "passed": passed,
        "rows": rows,
        "questions": questions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, nargs="+", choices=(10, 50, 100), default=[10, 50, 100])
    args = parser.parse_args()
    folder = (
        Path(__file__).resolve().parents[1]
        / "data"
        / "check65b"
        / time_of().strftime("%Y%m%dT%H%M%S%fZ")
    )
    folder.mkdir(parents=True)
    print(folder, flush=True)
    report = {"status": "incomplete", "runs": []}
    output = folder / "report.json"
    record(output, report)
    for n in args.size:
        published = stamp(time_of() - timedelta(minutes=1))
        for both in (False, True):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
                result = replay(Path(temp) / "trial", n, both, published)
            if both:
                require(result["sample"] == report["runs"][-1]["sample"], "different replay inputs")
                before = report["runs"][-1]["drain_ms"]
                result["passed"] &= result["drain_ms"] <= max(before * 1.3, before + 5000)
            report["runs"].append(result)
            record(output, report)
            print(n, both, result["drain_ms"], result["passed"], flush=True)
    report["status"] = "passed" if all(r["passed"] for r in report["runs"]) else "review"
    record(output, report)
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
