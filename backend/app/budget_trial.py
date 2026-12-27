"""6.5-A fixed 4 x 10 replay. No feed I/O, isolated match DB, shared service ledger."""

import argparse
from collections import Counter
from time import monotonic

from fastapi.testclient import TestClient

from .annual_setup import GENERATOR, QUERIES, live_client, verify_one
from .company_knowledge import load_version
from .db import LIVE, Database, stamp, time_of
from .grounding import VERSION
from .main import create_app
from .news_loop import Meter, exclusive
from .pipeline import NewsWorker
from .recheck65 import EXPECTED, copy_trial, decisions, fingerprint
from .repair_trial import open_copy, require
from .rngd import RngdError
from .rngd_answer import RngdAnswerer
from .sec_annual import Problem, record

ARTICLES = (88, 82, 1, 89)
COMPANIES = tuple(t.lower() for t in QUERIES)
AUTO_CAP = 39  # 4 shared embeddings and 35 pairs eligible at the event dates.
QUESTIONS = (
    "이 발표에서 이 회사가 맡은 역할과 과거 공시 내용이 어떻게 연결돼?",
    "그 공시에는 어떤 사업이나 위험이 구체적으로 적혀 있어? 이번 발표와 구분해서 설명해 줘.",
)


def prepare_copy(folder, report):
    db = copy_trial(folder)
    with db.transaction(True) as c:
        require(db.path == (folder / "trial.sqlite3").resolve() and db.path != LIVE.resolve())
        c.execute("DELETE FROM match_evidence")
        c.execute("DELETE FROM event_companies")
        docs = dict(c.execute("select company_id,doc_id from company_documents"))
        require(set(docs) == set(COMPANIES))
        report["waiting"] = [
            list(row)
            for row in c.execute("""select a.id,d.company_id
             from articles a join company_documents d on d.published_at>a.published_at
             where a.id in (88,82,1,89) order by a.id,d.company_id""")
        ]
    require(len(report["waiting"]) == 5)
    report["restart"] = {}
    with open_copy(db) as index:
        for cid, doc in docs.items():
            parts = load_version(db, 1, company_id=cid, document_id=doc)
            row = report["restart"][cid] = {"parts": len(parts)}
            verify_one(index, parts, row)
            require(row["reindexed"] == 0)
    return db


def questions(db, meter, report):
    history = []
    turns = report["turns"] = []

    def answer(data):
        turns[-1]["history"] = len(data.history)
        draft = RngdAnswerer(meter)(data)
        turns[-1]["citations"] = list(draft.citations) if draft else []
        return draft

    with TestClient(create_app(db, answerer=answer)) as api:
        cards = {}
        for ticker in QUERIES:
            response = api.get("/briefings", params={"tickers": ticker})
            require(response.status_code == 200)
            for card in response.json()["items"]:
                (match,) = card["matches"]
                key = (match["evidence"][0]["article_id"], ticker.lower())
                cards[key] = (card["event_id"], match["evidence"])
        require(set(cards) == {(a, t) for a, t, _, r, _ in decisions(db) if r in ("direct", "indirect")})
        if not cards:
            return
        key = (88, "msft") if (88, "msft") in cards else min(cards)
        eid, pair = cards[key]
        report["selected"] = list(key)
        for question in QUESTIONS:
            row = {"question": question}
            turns.append(row)
            response = api.post(
                "/ask",
                json={
                    "ticker": key[1].upper(),
                    "event_id": eid,
                    "question": question,
                    "history": history,
                },
            )
            row["http"] = response.status_code
            if response.status_code != 200:
                break
            result = response.json()
            row.update(
                status=result["answer_status"],
                answer=result["answer"],
                same_pair=result["evidence"] == pair,
                revision=result["revision"],
            )
            if row["status"] != "answered":
                break
            history.append({"question": question, "answer": row["answer"]})


def experiment(db, auto, ask, report, path, *, version=VERSION):
    require(auto.cap == AUTO_CAP and ask.cap == 2 and not auto.ids and not ask.ids)
    report.update(
        start=stamp(),
        automatic=auto.ids,
        questions=ask.ids,
        rounds=[],
        version=version,
        diagnostics=[],
        generation=auto.settings.model,
        embedding=auto.settings.embedding_model,
    )
    start = monotonic()
    try:
        with open_copy(db) as index:
            worker = NewsWorker(
                db, auto.settings, company_ids=COMPANIES, index=index, match_version=version
            )
            worker.client = auto
            report["diagnostics"] = worker.diagnostics
            search = index.search
            for aid in ARTICLES:
                with db.transaction() as c:
                    eid = c.execute("SELECT event_id FROM articles WHERE id=?", (aid,)).fetchone()[0]
                seen = {}

                def capture(vector, *, company_id, event_at, limit, cache=seen, **options):
                    hits = tuple(
                        search(vector, company_id=company_id, event_at=event_at, limit=limit, **options)
                    )
                    require(
                        len(hits) == 5
                        and all(
                            p.company_id == company_id and time_of(p.published_at) <= time_of(event_at)
                            for p in hits
                        )
                    )
                    cache[company_id] = [p.part_id for p in hits]
                    return hits

                index.search = capture
                n = len(auto.ids)
                states = worker._analyze(eid, 1)
                report["rounds"].append(
                    {"article": aid, "states": states, "candidates": seen, "calls": len(auto.ids) - n}
                )
                record(path, report)
                print(
                    "Article",
                    aid,
                    "requests",
                    len(auto.ids) - n,
                    dict(Counter(states.values())),
                    flush=True,
                )
                require(len(auto.ids) - n == len(seen) + 1)
        questions(db, ask, report)
    finally:
        report.update(end=stamp(), elapsed_ms=round(1000 * (monotonic() - start)), pairs=decisions(db))
        record(path, report)
    with db.transaction() as c:
        require(fingerprint(c) == EXPECTED)
    rows = report["pairs"]
    require(
        len(rows) == 40
        and sorted([a, t] for a, t, s, _, _ in rows if s == "pending") == report["waiting"]
    )
    require(len(auto.ids) == 44 - len(report["waiting"]) and all(r[2] != "failed" for r in rows))
    turns = report["turns"]
    require(
        len(ask.ids) == len(turns) == 2
        and all(
            t.get("same_pair")
            and t.get("history") == i
            and sorted(t.get("citations", [])) == [1, 2]
            and t["revision"] == 1
            and t["status"] == "answered"
            for i, t in enumerate(turns)
        )
        and turns[0]["answer"] != turns[1]["answer"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    base = LIVE.parent / "check65a"
    with exclusive(base / "trial"):
        folder = base / time_of().strftime("%Y%m%dT%H%M%S%fZ")
        report = {"mode": "live", "status": "incomplete"}
        path = folder / "report.json"
        db = prepare_copy(folder, report)
        print(path, "ready, waiting pairs", len(report["waiting"]), flush=True)
        cfg = live_client().settings
        require(cfg.model == GENERATOR)
        ledger = Database(LIVE)
        auto = Meter(cfg, ledger, AUTO_CAP, purpose="auto")
        ask = Meter(cfg, ledger, 2, purpose="ask")
        require(auto.room() >= AUTO_CAP and ask.room() >= 2)
        try:
            experiment(db, auto, ask, report, path)
            report["status"] = "ok"
        finally:
            record(path, report)
            print(report["status"], "requests", len(auto.ids) + len(ask.ids))


if __name__ == "__main__":
    try:
        main()
    except (Problem, RngdError) as exc:
        print("Check report", str(exc))
        raise SystemExit(2) from None
