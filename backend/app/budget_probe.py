"""Diagnostic only. Keep original judgments and scores. --check makes no external requests."""

import argparse
import json

from .annual_setup import GENERATOR, live_client
from .company_knowledge import load_version
from .db import LIVE, Database, stamp, time_of
from .grounding import VERSION
from .match_store import _mention, load_match_input
from .matches import judge
from .news_loop import Meter, exclusive
from .recheck65 import EXPECTED, decisions, fingerprint
from .repair_trial import require
from .sec_annual import record

BASE = LIVE.parent / "check65a" / "20261227T053003906415Z"
CASES = (
    (88, "amd", ""),
    (1, "meta", "Meta"),
    (1, "googl", "Google"),
    (82, "aapl", ""),
    (82, "amzn", ""),
)
RULE = (
    "대표 공시가 단순한 계약 위험 도입문에 그치거나 산업 분야만 일치하고 "
    "이번 조치가 해당 사업에 구체적으로 적용될 근거가 없다면 판단을 보류한다.\n"
)


def inputs():
    old = json.loads((BASE / "report.json").read_text(encoding="utf-8"))
    require(old["version"] == VERSION == 9 and len(old["automatic"] + old["questions"]) == 41)
    db = Database(BASE / "trial.sqlite3")
    require(decisions(db) == old["pairs"])
    with db.transaction() as c:
        require(fingerprint(c) == EXPECTED)
        for aid, cid, alias in CASES:
            eid, body = c.execute(
                "select event_id,body_text from articles where id=?", (aid,)
            ).fetchone()
            event = load_match_input(db, eid, 1, cid)
            if alias:
                passage = _mention(body, alias)
                require(not event.official_context and passage and "founding partner" in passage)
                event = event.model_copy(update={"official_context": passage})
            doc = c.execute(
                "select doc_id from company_documents where company_id=?", (cid,)
            ).fetchone()[0]
            parts = {p.part_id: p for p in load_version(db, 1, company_id=cid, document_id=doc)}
            ids = next(r["candidates"][cid] for r in old["rounds"] if r["article"] == aid)
            hits = tuple(parts[k] for k in ids)
            require(
                len(set(ids)) == 5
                and all(time_of(p.published_at) <= time_of(event.published_at) for p in hits)
            )
            yield event, hits, RULE if aid == 82 else ""


def run(cases, send, report):
    for event, hits, prefix in cases:
        codes = []
        result = judge(
            event,
            lookup=lambda items=hits, **kw: items,
            generate=lambda text, rule=prefix: send(rule + text),
            prompt_version=VERSION,
            on_hold=codes.append,
            on_rejection=codes.append,
        )
        report["rows"].append(
            {
                "article": event.article_id,
                "company": event.company_id,
                "state": result.relation or result.state,
                "codes": codes,
                "reason": result.reason_ko,
                "parts": [x.part_id for x in result.evidence_pairs],
            }
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--live", action="store_true")
    args = parser.parse_args()
    output = BASE / "probe.json"
    with exclusive(BASE.parent / "trial"):
        cases = list(inputs())
        report = {"rows": [], "start": stamp()}
        if args.check:

            def mock(text):
                require("candidates" in text)
                return json.dumps(
                    {
                        "relation": None,
                        "reason_ko": "확인이 필요합니다.",
                        "unknown_ko": "영향은 확인되지 않았습니다.",
                        "candidate_numbers": [],
                        "link": "",
                        "news_span": "",
                        "filing_span": "",
                    }
                )

            run(cases, mock, report)
            require(len(report["rows"]) == 5 and all(r["state"] == "held" for r in report["rows"]))
            print("5 inputs verified, offline")
            return
        require(not output.exists())
        cfg = live_client().settings
        require(cfg.model == GENERATOR)
        meter = Meter(cfg, Database(LIVE), 5, purpose="auto")
        require(meter.room() == 5)
        report["ids"] = meter.ids
        record(output, report)
        try:
            run(cases, meter.generate_match, report)
        finally:
            report["end"] = stamp()
            record(output, report)
            print(output, len(meter.ids), "requests")


if __name__ == "__main__":
    main()
