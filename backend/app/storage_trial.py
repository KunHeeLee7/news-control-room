"""Offline 6.5-C replay. Requires saved 6.3 SEC and a closed 6.5-A.1 trial."""

import argparse
import hashlib
import json
import math
import os
import shutil
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter

from .annual_setup import DIM, MODEL
from .briefings import list_briefings
from .db import LIVE, Database, stamp, time_of
from .fed_feed import _archive
from .filing_index import FilingIndex
from .sec_annual import COMPANIES, HOME
from .service_snapshot import backup, reconcile, restore
from .snapshots import LATEST_VERSION, TABLES, copy_verified
from .storage_policy import UsageBlocked, check_space, expire_logs

FIXED = "2025-01-01T00:00:00Z"


def grow(db, target):
    with db.transaction() as c:
        size = c.execute("SELECT count(*) FROM articles").fetchone()[0]
    source = db.source("Archive", "official", "https://example.org/archive", 1)
    for start in range(size, target, 500):
        stop = min(start + 500, target)
        batch = [
            {
                "title": f"Historical release {i}",
                "url": f"https://example.org/{i}",
                "publisher": "Archive",
                "published_at": FIXED,
                "body": "Stored text. " * 80,
            }
            for i in range(start, stop)
        ]
        ids = db.save_batch(source, batch, cursor=str(stop))["new"]
        with db.transaction(True) as c:
            c.executemany("UPDATE articles SET state='excluded' WHERE id=?", [(x,) for x in ids])
            for aid in ids[::10]:
                eid = f"archive-{aid}"
                c.execute(
                    """INSERT INTO events(id,status,title_ko,summary_ko,key_label,key_value,why_ko,good_ko,worry_ko,importance,importance_reason,reliability,buzz,published_at,changed_at,created_at)
                VALUES(?,'신규','자료','과거 자료','단위','1','근거','장점','주의',3,'시험',0.5,0.5,?,?,?)""",
                    (eid, FIXED, FIXED, FIXED),
                )
                c.execute(
                    "UPDATE articles SET state='done', event_id=?,relation='신규',tries=1 WHERE id=?",
                    (eid, aid),
                )
                c.execute(
                    "INSERT INTO event_updates(event_id,article_id,change_ko,published_at) VALUES(?,?,'시험',?)",
                    (eid, aid, FIXED),
                )
                c.execute(
                    "INSERT INTO event_versions VALUES(?,1,?,'create','{}',?,NULL,NULL)",
                    (eid, aid, FIXED),
                )
                c.execute(
                    """INSERT INTO event_companies(event_id,revision,company_id,state,relation,judged_at)
                SELECT ?,1,company_id,'done','unrelated',? FROM companies""",
                    (eid, FIXED),
                )


def size(path):
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def measure(db, index, n):
    path = db.path
    samples = {k: [] for k in ("save", "feed", "briefings", "search")}

    def timed(k, fn, *args, **kw):
        begin = perf_counter()
        value = fn(*args, **kw)
        samples[k].append((perf_counter() - begin) * 1000)
        return value

    sid = db.source("Probe", "official", "https://example.org/probe", 1)
    vector = [1.0] + [0.0] * (DIM - 1)
    for i in range(20):
        data = [
            {
                "title": "One",
                "url": f"https://example.org/{n}/{i}",
                "publisher": "Probe",
                "published_at": FIXED,
                "body": "A" * 1024,
            }
        ]
        if not timed("save", db.save_batch, sid, data)["new"]:
            raise ValueError("Expected insertion")
        timed("feed", db.load_lists)
        if not timed("briefings", list_briefings, db, list(COMPANIES)).items:
            raise ValueError("Missing original cards")
        company = list(COMPANIES)[i % 10].lower()
        hits = timed("search", index.search, vector, company_id=company, event_at=stamp())
        if not hits or any(p.company_id != company for p in hits):
            raise ValueError("Search mismatch")
    with db.transaction() as c:
        counts = {
            t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("articles", "events", "event_companies")
        }
    if counts["articles"] != n:
        raise ValueError("Unexpected volume")
    return {
        "counts": counts,
        "save_ms": [round(ms, 2) for ms in samples["save"]],
        "p95_ms": {k: round(sorted(v)[math.ceil(0.95 * len(v)) - 1], 2) for k, v in samples.items()},
        "bytes": {
            "db": size(path),
            "wal": size(Path(str(path) + "-wal")),
            "filings": size(Path(str(path) + ".filings")),
            "sec": size(path.parent / "annual/sec"),
            "index": size(index.path),
            "logs": size(path.parent / "diagnostics"),
            "free": check_space(path.parent),
        },
    }


def fingerprint(db):
    with db.transaction() as c:
        result = {}
        for name in TABLES[LATEST_VERSION]:
            value = hashlib.sha256()
            for row in c.execute(f"SELECT * FROM {name} ORDER BY rowid"):
                value.update(repr(tuple(row)).encode())
            result[name] = value.hexdigest()
        return result


def rehearse(folder, db, level):
    n = level["counts"]["articles"]
    saved = folder / f"snapshot-{n}"
    start = perf_counter()
    info = backup(folder, saved)
    level["backup_s"] = round(perf_counter() - start, 3)
    level["bytes"]["backup"] = size(saved)
    level["snapshot"] = info
    if n != 100000:
        return
    before = fingerprint(db)
    log = folder / "diagnostics/worker-2020-01-01.log"
    log.write_text("expired")
    os.utime(log, (1600000000, 1600000000))
    if expire_logs(folder, date.today(), apply=True) != [log.name] or fingerprint(db) != before:
        raise ValueError("Unintended cleanup")
    restored = folder / "restored"
    start = perf_counter()
    result = restore(saved, restored, info["sha256"])
    level["restore_s"] = round(perf_counter() - start, 3)
    recovered = Database(restored / "news.sqlite3")
    if fingerprint(recovered) != before:
        raise ValueError("Changed rows")
    for suffix in ("corrections", "quarantine", "filings/tracking"):
        name = "news.sqlite3." + suffix

        def files(base, name=name):
            return {p.name: p.read_bytes() for p in (base / name).iterdir() if p.is_file()}

        if not files(folder) or files(folder) != files(restored):
            raise ValueError("Archive mismatch")
    level["tables_verified"] = len(before)
    level["restore"] = result
    now = time_of()

    def reserve(store):
        return store.reserve_call(
            "trial",
            now - timedelta(hours=1),
            now + timedelta(hours=1),
            2,
            {"task": "ask", "model": "mock"},
        )

    if not reserve(db):
        raise ValueError("Unable to record later usage")
    try:
        reserve(recovered)
    except UsageBlocked:
        pass
    else:
        raise ValueError("Unconfirmed ledger usable")
    level["ledger"] = reconcile(restored, db.path)
    if level["ledger"]["added"] != 1 or reserve(recovered) is not None:
        raise ValueError("Usage mismatch")
    level["post_recovery_remaining"] = 0


def run(seed):
    folder = LIVE.parent / "check65c" / time_of().strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    check_space(folder, required=2 * 1024**3)
    path = folder / "news.sqlite3"
    copy_verified(seed / "trial.sqlite3", path)
    files = folder / "news.sqlite3.filings"
    shutil.copytree(seed / "trial.sqlite3.filings", files)
    shutil.copytree(HOME / "check-watch", files / "tracking")
    shutil.copytree(HOME / "sec", folder / "annual/sec")
    shutil.copytree(seed / "trial.knowledge.chroma", folder / "news.knowledge.chroma")
    db = Database(path)

    for suffix in ("corrections", "quarantine"):
        _archive(db, {"type": suffix, "trial": True}, suffix=suffix)
    start = time_of()
    db.reserve_call("trial", start, start + timedelta(days=1), 50, {"model": "mock", "task": "ask"})
    (folder / "diagnostics").mkdir()
    report = {"utc": stamp(), "model_calls": 0, "levels": []}
    for n in (1000, 10000, 100000):
        with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index, db.batch_connection():
            grow(db, n - 20)
            level = measure(db, index, n)
        rehearse(folder, db, level)
        report["levels"].append(level)
        (folder / "report.json").write_text(json.dumps(report, indent=2))
        print(level, flush=True)
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=Path)
    args = parser.parse_args()
    run(args.seed)
