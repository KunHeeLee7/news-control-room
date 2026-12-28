"""Opt-in I3 cold restore test. Use a trusted 6.5-C snapshot, never a live directory."""

import json
import os
import shutil
from datetime import timedelta
from pathlib import Path

from test_company_filings import Sec, poll
from test_filing_identity import move, rename
from test_pipeline import rows
from test_us_feeds import AT

from app import service_snapshot as ss
from app.db import Database


def test_restored_issuers_and_correction(tmp_path):
    source = Path(os.environ["NCR_FILING_SNAPSHOT"]).resolve(strict=True)

    def hashes():
        return {f.relative_to(source).as_posix(): ss.digest(f) for f in source.rglob("*") if f.is_file()}

    before = hashes()
    manifest = json.loads((source / "snapshot.json").read_bytes())
    assert manifest["counts"]["articles"] == 1000
    assert all(before[k] == v for k, v in manifest["files"].items())
    home = tmp_path / "service"
    shutil.copytree(source, home, ignore=shutil.ignore_patterns("snapshot.json"))
    db = Database(home / ss.DB)
    sec = Sec()
    sec.add(1)
    sec.add(2, form="8-K/A")
    fixed = sec.add(3)
    rename(sec, "../invalid.htm", 2)
    first = poll(db, sec)["companies"]["NVDA"]
    assert (first["new"], first["quarantined"]) == (2, 1)
    assert rows(db, "select count(*) from articles") == [(1002,)]
    cold = tmp_path / "cold"
    receipt = ss.backup(home, cold)
    target = tmp_path / "restored"
    restored = ss.restore(cold, target, receipt["sha256"])
    for result in (receipt, restored):
        assert all(result[k] == v for k, v in manifest["checked"].items())
    assert restored["usage"] == "blocked"
    copy = Database(target / ss.DB)
    quarantine = ss.DB + ".quarantine"
    old = {f.name: ss.digest(f) for f in (source / quarantine).glob("*.json")}
    saved = {f.name: ss.digest(f) for f in (target / quarantine).glob("*.json")}
    assert old.items() <= saved.items()
    (added,) = saved.keys() - old.keys()
    rejected = json.loads((target / quarantine / added).read_bytes())
    assert rejected["reason"] == "invalid_path" and "SEC 8-K" in rejected["publisher"]
    repeated = move(sec, "renamed.htm")
    assert poll(copy, sec, AT + timedelta(minutes=14))["status"] == "waiting"
    again = poll(copy, sec, AT + timedelta(minutes=16))["companies"]["NVDA"]
    assert (again["new"], again["quarantined"]) == (0, 1)
    rename(sec, "r3.htm", 2)
    assert poll(copy, sec, AT + timedelta(minutes=32))["new"] == 1
    assert poll(copy, sec, AT + timedelta(minutes=48))["new"] == 0
    assert repeated not in sec.seen and sec.seen.count(fixed) == 1
    for table, count in (("articles", 1003), ("company_documents", 10), ("model_calls", 1)):
        assert rows(copy, f"select count(*) from {table}") == [(count,)]
    assert rows(copy, "PRAGMA integrity_check") == [("ok",)]
    assert not rows(copy, "PRAGMA foreign_key_check")
    assert hashes() == before
    print("I3 restore", restored, "original files unchanged", len(before))
