"""Paired recheck of frozen 6.5 cards. No feed requests, no writes to the reference trial."""

import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing

from .annual_setup import GENERATOR, live_client
from .company_knowledge import load_version
from .db import LIVE, Database, stamp, time_of
from .eval56 import COMPANIES
from .grounding import VERSION
from .match_recovery import _retry, failed_targets
from .match_store import _write_match, load_match_input
from .matches import judge
from .news_loop import TRIAL, Meter, exclusive
from .pipeline import NewsWorker
from .repair_trial import open_copy, require
from .rngd import RngdError
from .sec_annual import Problem, record

SOURCE = "20261227T045845793649Z"
BASE = LIVE.parent / "check65" / SOURCE
EXPECTED = "b7c69c055ef9c8b14d2043750e467c23ea8033aabcac524a02b85f46db2ec3f5"
LIMIT = 33


def fingerprint(c):
    rows = []
    for table in ("articles", "events", "event_versions", "companies", "company_documents"):
        rows.append([tuple(x) for x in c.execute(f"SELECT * FROM {table} ORDER BY 1,2")])
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def copy_trial(folder):
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / "trial.sqlite3"
    with closing(sqlite3.connect((BASE / path.name).as_uri() + "?mode=ro", uri=True)) as old:
        require(fingerprint(old) == EXPECTED)
        with closing(sqlite3.connect(path)) as new:
            old.backup(new)
    for name in ("trial.sqlite3.filings", "trial.knowledge.chroma"):
        shutil.copytree(BASE / name, folder / name)
    return Database(path)


def saved(db):
    with db.transaction() as c:
        require(fingerprint(c) == EXPECTED)
        return {r["match_id"]: tuple(r) for r in c.execute("SELECT * FROM event_companies")}


def decisions(db):
    with db.transaction() as c:
        rows = c.execute("""SELECT v.article_id,m.company_id,m.state,m.relation,e.part_id
            FROM event_companies m JOIN event_versions v ON v.event_id=m.event_id AND v.revision=m.revision
            LEFT JOIN match_evidence e ON m.match_id=e.match_id AND e.evidence_rank=1 ORDER BY m.match_id""")
        return [list(x) for x in rows]


def control(db, meter, *, version=VERSION):
    with db.transaction() as c:
        doc = c.execute("SELECT doc_id FROM company_documents WHERE company_id='nvda'").fetchone()[0]
        eid = c.execute("SELECT event_id FROM articles WHERE id=1").fetchone()[0]
    parts = load_version(db, 1, company_id="nvda", document_id=doc)
    (lead,) = [p for p in parts if p.part_id == "business-30"]
    require("GeForce NOW" in lead.text)
    title, summary = COMPANIES[2]
    example = load_match_input(db, eid, 1, "nvda").model_copy(
        update={
            "event_id": "synthetic",
            "title_ko": title,
            "summary_ko": summary,
            "official_context": None,
        }
    )
    reasons = []
    result = judge(
        example,
        lookup=lambda **_: [lead],
        generate=meter.generate_match,
        prompt_version=version,
        on_hold=reasons.append,
        on_rejection=reasons.append,
    )
    return {
        "state": result.state,
        "relation": result.relation,
        "codes": reasons,
        "parts": [pair.part_id for pair in result.evidence_pairs],
    }


def compare(folder, meter, report):
    db = copy_trial(folder / "selected")
    original = saved(db)
    targets = failed_targets(db)
    require([t.match_id for t in targets] == [2, 3, 11])
    report["baseline"] = decisions(db)
    with open_copy(db) as index:
        for target in targets:
            start = len(meter.ids)
            result = _retry(db, target, index, meter, VERSION)
            report["selected"].append(
                [target.match_id, result.state, result.relation, len(meter.ids) - start]
            )
            require(len(meter.ids) - start <= 2)
    after = saved(db)
    require(
        after.keys() == original.keys()
        and all(after[k] == v for k, v in original.items() if k not in (2, 3, 11))
    )
    require(not (folder / "paired").exists())
    paired = copy_trial(folder / "paired")
    require(saved(paired) == original)
    # Only reset the private, freshly created copy. Keep the 4 published versions and all 103 articles.
    with paired.transaction(True) as c:
        require(
            paired.path == (folder / "paired" / "trial.sqlite3").resolve() and paired.path != db.path
        )
        c.execute("DELETE FROM match_evidence")
        c.execute("DELETE FROM event_companies")
    with open_copy(paired) as index:
        worker = NewsWorker(
            paired, meter.settings, company_ids=TRIAL, index=index, match_version=VERSION
        )
        worker.client = meter
        original_search = index.search
        for aid in (88, 82, 1, 89):
            with paired.transaction() as c:
                eid = c.execute("SELECT event_id FROM articles WHERE id=?", (aid,)).fetchone()[0]
            seen = {}

            def capture(vector, *, company_id, event_at, limit, cache=seen):
                hits = tuple(
                    original_search(vector, company_id=company_id, event_at=event_at, limit=limit)
                )
                require(company_id not in cache and len(hits) == 5)
                cache[company_id] = hits
                return hits

            index.search = capture
            before = len(meter.ids)
            actual = worker._analyze(eid, 1)
            item = {"article": aid, "new": actual, "new_calls": len(meter.ids) - before, "pairs": []}
            report["rounds"].append(item)
            for company in TRIAL:
                if company not in seen:
                    require((aid, company, actual[company]) == (89, "msft", "pending"))
                    continue
                event = load_match_input(paired, eid, 1, company)
                parts = seen[company]
                require(all(time_of(p.published_at) <= time_of(event.published_at) for p in parts))
                codes = []
                details = {}

                def fields(info, out=details):
                    out.update({k: info[k] for k in ("reason_ko", "unknown_ko")})

                old = judge(
                    event,
                    lookup=lambda hits=parts, **_: hits,
                    generate=meter.generate,
                    prompt_version=7,
                    detailed_diagnostics=True,
                    on_rejection=codes.append,
                    on_hold=codes.append,
                    on_invalid_fields=fields,
                )
                item["pairs"].append(
                    {
                        "company": company,
                        "previous": old.relation or old.state,
                        "codes": codes,
                        "fields": details,
                        "ids": [[p.document_id, p.document_version, p.part_id] for p in parts],
                    }
                )
            require(item["new_calls"] == 1 + len(seen))
            report["diagnostics"] = worker.diagnostics
            record(folder / "report.json", report)
        require(worker.resume_one() is None)
        report["waiting"] = list(worker.waiting().values())
    report["final"] = decisions(paired)
    require(len(saved(paired)) == 12)
    report["positive"] = control(paired, meter)
    require(len(meter.ids) == LIMIT)


def replay(folder, meter, report):
    frozen = BASE.parent / "rechecks" / "20261227T051224054833Z" / "report.json"
    raw = frozen.read_bytes()
    require(
        hashlib.sha256(raw).hexdigest()
        == "cc0b0fa0189ef0279a869f381a101900a81cb6ffe23bc0394a7b20e6188b0b12"
    )
    old = json.loads(raw)
    report["reference"] = frozen.parent.name
    db = copy_trial(folder / "paired")
    report["baseline"] = decisions(db)
    require(report["baseline"] == old["baseline"])
    cache = {}
    report["diagnostics"] = []
    for row in old["rounds"]:
        aid = row["article"]
        with db.transaction() as c:
            eid = c.execute("SELECT event_id FROM articles WHERE id=?", (aid,)).fetchone()[0]
        item = {"article": aid, "pairs": []}
        report["rounds"].append(item)
        for pair in row["pairs"]:
            company = pair["company"]
            event = load_match_input(db, eid, 1, company)
            hits = []
            for doc, version, part in pair["ids"]:
                key = company, doc, version
                if key not in cache:
                    cache[key] = {
                        p.part_id: p
                        for p in load_version(db, version, company_id=company, document_id=doc)
                    }
                hits.append(cache[key][part])
            require(len(hits) == 5)
            codes = []
            details = {}

            def fields(info, out=details):
                out.update({k: info[k] for k in ("reason_ko", "unknown_ko")})

            result = judge(
                event,
                lookup=lambda parts=hits, **_: parts,
                generate=meter.generate_match,
                prompt_version=VERSION,
                on_hold=codes.append,
                on_rejection=codes.append,
                on_invalid_fields=fields,
            )
            item["pairs"].append({"company": company, "ids": pair["ids"]})
            if codes:
                report["diagnostics"].append(
                    {"article_id": aid, "company": company, "code": codes[0], **details}
                )
            with db.transaction(write=True) as c:
                mid = c.execute(
                    "SELECT match_id FROM event_companies WHERE event_id=? AND revision=1 AND company_id=?",
                    (eid, company),
                ).fetchone()[0]
                _write_match(db, c, result, replace_id=mid)
        record(folder / "report.json", report)
    report["final"] = decisions(db)
    require(len(saved(db)) == 12)
    report["positive"] = control(db, meter)
    require(len(meter.ids) == 12)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument(
        "--replay", action="store_true", help="Use verified previous candidates with no new embeddings"
    )
    args = p.parse_args()
    limit = 12 if args.replay else LIMIT
    root = BASE.parent / "rechecks"
    folder = root / time_of().strftime("%Y%m%dT%H%M%S%fZ")
    with exclusive(root / "trial"):
        with closing(sqlite3.connect((BASE / "trial.sqlite3").as_uri() + "?mode=ro", uri=True)) as c:
            require(fingerprint(c) == EXPECTED)
        client = live_client()
        require(client.settings.model == GENERATOR)
        meter = Meter(client.settings, Database(LIVE), limit)
        if meter.room() < limit:
            raise Problem("insufficient_budget")
        report = {
            "source": SOURCE,
            "fingerprint": EXPECTED,
            "start": stamp(),
            "version": VERSION,
            "status": "running",
            "selected": [],
            "rounds": [],
            "ids": meter.ids,
        }
        print("Output", folder, "maximum", limit, flush=True)
        try:
            (replay if args.replay else compare)(folder, meter, report)
            report["status"] = "measured"
        finally:
            report["end"] = stamp()
            record(folder / "report.json", report)
        print("Measured", len(meter.ids), "calls. Review held and rejected decisions separately.")
        for row in report["final"]:
            print(*row)
        print("Control", report["positive"])


if __name__ == "__main__":
    try:
        main()
    except (Problem, RngdError, OSError, ValueError, sqlite3.Error) as exc:
        print("Stopped", type(exc).__name__)
        raise SystemExit(2) from None
