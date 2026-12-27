"""Replay a synthetic NVDA event against a disposable copy of the real annual index."""

import argparse
import json

from .annual_setup import DIM, ENDPOINT, GENERATOR, MODEL, live_client
from .company_knowledge import load_version
from .db import Database, stamp, time_of
from .filing_index import _id
from .match_store import visible_match
from .pipeline import PROMPT_VERSION, NewsWorker
from .repair_trial import clone, open_copy, require
from .rngd import RngdSettings
from .rngd_experiment import timer
from .sec_annual import HOME, record

KEY = ("trial64a", 1, "nvda")


def publish(db):
    at = "2026-12-20T00:00:00Z"
    source = db.source("Test", "official", "https://example.org/test64a", 15)
    db.save_batch(
        source,
        [
            {
                "publisher": "Test",
                "title": "Synthetic NVIDIA event",
                "url": "https://example.org/test64a/article",
                "published_at": at,
                "body": "Synthetic test only. NVIDIA announced a new data center GPU. " * 12,
            }
        ],
        now=at,
    )
    job = db.claim_next(at)
    decision = {
        "action": "create",
        "relation": "신규",
        "prompt_version": PROMPT_VERSION,
        "model": "fixture",
        "card": {
            "title_ko": "엔비디아(NVDA), 데이터센터용 GPU 신제품 공개",
            "summary_ko": "엔비디아가 인공지능 데이터센터에 공급할 그래픽 처리 장치를 공개했다.",
            "importance": 3,
            "key_label": "대상",
            "key_value": "데이터센터",
            "why_ko": "데이터센터 제품군에 관한 소식이다.",
            "importance_reason": "신제품 발표다.",
            "good_ko": "확인 필요",
            "worry_ko": "확인 필요",
        },
    }
    db.apply_result(job["article_id"], job["tries"], decision, at, new_id=KEY[0])


class Limited:
    def __init__(self, client, vector, report):
        self.client = client
        self.vector = vector
        self.calls = report["calls"]
        self.timed = timer(self.calls)

    def embed(self, text):
        require(not self.calls)
        return self.timed("embed", self.client.embed if self.client else lambda _: self.vector, text)

    def generate(self, prompt):
        require(len(self.calls) == 1)

        def mock(_):
            return json.dumps(
                {
                    "relation": "direct",
                    "candidate_numbers": [1],
                    "reason_ko": "엔비디아가 직접 발표했습니다.",
                    "unknown_ko": "매출 영향은 알 수 없습니다.",
                }
            )

        return self.timed("generate", self.client.generate if self.client else mock, prompt)


def run(live):
    folder = HOME / "ready-trials" / time_of().strftime("%Y%m%dT%H%M%S%fZ")
    db = clone(folder)
    out = folder / "result.json"
    cfg = RngdSettings(ENDPOINT, "offline-only", GENERATOR, MODEL, DIM, 60, max_retries=0)
    report = {"status": "incomplete", "live": live, "synthetic_news": True, "calls": []}
    try:
        publish(db)
        with db.transaction() as c:
            doc = c.execute("SELECT doc_id FROM company_documents WHERE company_id='nvda'").fetchone()[0]
        parts = load_version(db, 1, company_id="nvda", document_id=doc)
        with open_copy(db) as idx:
            part = parts[0]
            key = _id(part)
            vector = idx.collection.get(ids=[key], include=["embeddings"])["embeddings"][0].tolist()
            idx.collection.delete(ids=[key])
            worker = NewsWorker(db, cfg, company_ids=["nvda"], index=idx)
            worker.client = Limited(None, vector, report)
            require(worker.run_once()["companies"] == {"nvda": "pending"})
            require(worker.waiting() == {KEY: "index_incomplete"})
            require(worker.filings_ready() is None and not report["calls"])
            report["waiting_calls"] = 0

            def reuse(text):
                require(text == part.text)
                return vector

            require(idx.index_version("nvda", doc, 1, embed=reuse) == 1)
        print(
            "Synthetic event, verified SEC index. Maximum live requests:", 2 if live else 0, flush=True
        )
        client = live_client() if live else None
        if client:
            require(client.settings.model == GENERATOR)
        report["utc"] = stamp()
        db = Database(db.path)
        with open_copy(db) as idx:
            worker = NewsWorker(db, cfg, company_ids=["nvda"], index=idx)
            worker.client = Limited(client, vector, report)
            result = worker.run_once()
            report["state"] = result["companies"]["nvda"]
            require(worker.filings_ready() is worker.resume_one() is None)
            require(len(report["calls"]) == 2 and idx.collection.count() == 2450)
            visible = visible_match(db, *KEY)
            require(visible and visible.primary in parts and visible.result.relation == "direct")
            report.update(
                doc=doc,
                lead=visible.primary.part_id,
                relation=visible.result.relation,
                duplicate_calls=0,
                rows=idx.collection.count(),
            )
        report["status"] = "ok"
    finally:
        report["end"] = stamp()
        record(out, report)
        print(out, report["status"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    run(parser.parse_args().live)
