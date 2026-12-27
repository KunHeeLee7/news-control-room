import json
import os
import sqlite3
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app import service_snapshot as ss
from app import storage_policy as sp
from app.db import Database, time_of
from app.snapshots import check_integrity, copy_verified


def call(db, limit=2):
    now = time_of()
    return db.reserve_call(
        "local",
        now - timedelta(hours=1),
        now + timedelta(hours=1),
        limit,
        {"model": "local", "task": "ask"},
    )


def test_thresholds_stop_new_work(tmp_path, monkeypatch):
    db = Database(tmp_path / "news.sqlite3")
    space = SimpleNamespace(free=sp.WARN)
    monkeypatch.setattr(sp.shutil, "disk_usage", lambda _: space)
    assert sp.check_space(tmp_path) == sp.WARN
    space.free = sp.WARN - 1
    with pytest.warns(RuntimeWarning, match="storage_warning"):
        db.source("Example", "official", "https://example.org/rss", 1)
    space.free = sp.STOP
    with pytest.warns(RuntimeWarning):
        sp.check_space(tmp_path)
    with pytest.raises(sp.StorageFull):
        sp.check_space(tmp_path, required=1)
    space.free -= 1
    with pytest.raises(sp.StorageFull):
        call(db)
    with db.transaction() as c:
        assert c.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0] == 0
    space.free = sp.WARN
    assert call(db)


def test_real_sqlite_full_retains_cursor_and_pending(tmp_path):
    db = Database(tmp_path / "news.sqlite3")
    source = db.source("Example", "official", "https://example.org/rss", 1)
    item = {
        "title": "Example",
        "published_at": time_of(),
        "url": "https://example.org/1",
        "publisher": "Example",
    }
    db.save_batch(source, [item], "prior")
    with db.batch_connection():
        with db.transaction() as c:
            pages = c.execute("PRAGMA page_count").fetchone()[0]
            c.execute(f"PRAGMA max_page_count={pages + 1}")
        with pytest.raises(sqlite3.OperationalError) as error:
            db.save_batch(source, [dict(item, url="https://example.org/2", body="x" * 1000000)], "new")
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    with db.transaction() as c:
        check_integrity(c)
        assert c.execute("SELECT cursor_value FROM sources").fetchone()[0] == "prior"
        assert c.execute("SELECT COUNT(*) FROM articles WHERE state='pending'").fetchone()[0] == 1


def test_retain_all_but_expired_diagnostics(tmp_path):
    folder = tmp_path / "diagnostics"
    folder.mkdir()
    old = folder / "worker-2026-01-01.log"
    keep = [
        folder / "worker-2026-02-02.log",
        folder / "worker-2026-01-32.log",
        folder / "worker-2026-01-02.json",
        tmp_path / old.name,
        folder / "worker-2026-01-03.log",
    ]
    for file in [old, *keep]:
        file.write_text("record")
        os.utime(file, (1600000000, 1600000000))
    os.utime(keep[-1], (1800000000, 1800000000))
    today = date(2026, 3, 4)
    assert sp.expire_logs(tmp_path, today) == [old.name] and old.exists()
    assert sp.expire_logs(tmp_path, today, apply=True) == [old.name]
    assert not old.exists() and all(f.exists() for f in keep)


def recovered(tmp_path):
    original = Database(tmp_path / "active.sqlite3")
    assert call(original)
    folder = tmp_path / "restored"
    folder.mkdir()
    path = folder / ss.DB
    copy_verified(original.path, path)
    hold = sp.usage_hold(path)
    hold.parent.mkdir()
    hold.touch()
    return original, Database(path), hold


def test_unverified_usage_then_merge_timeout_and_unfinished(tmp_path):
    db, restored, hold = recovered(tmp_path)
    db.finish_call(call(db), "timeout", 23)
    with pytest.raises(sp.UsageBlocked):
        call(restored)
    assert ss.reconcile(restored.path.parent, db.path)["added"] == 1
    assert not hold.exists() and call(restored) is None
    with restored.transaction() as c:
        assert [r[0] for r in c.execute("SELECT outcome FROM model_calls ORDER BY id")] == [
            "started",
            "timeout",
        ]


def test_reject_wrong_or_incomplete_ledger(tmp_path):
    _, restored, hold = recovered(tmp_path)
    other = Database(tmp_path / "other.sqlite3")
    call(other)
    with pytest.raises(ValueError, match="gap"):
        ss.reconcile(restored.path.parent, other.path)
    with pytest.raises(ValueError):
        ss.reconcile(restored.path.parent, restored.path)
    assert hold.exists()
    with restored.transaction() as c:
        assert c.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 1


@pytest.mark.parametrize("bad", ["receipt", "tracking", "verified", "db", "index"])
def test_damage_not_published(tmp_path, bad):
    paths = {
        "tracking": ss.FILES + "/tracking/MSFT.json",
        "verified": ss.INDEX + "/verified/v.json",
        "db": ss.DB,
        "index": ss.INDEX + "/chroma.sqlite3",
        "sec": ss.SEC + "/manifest.json",
    }
    for name in paths.values():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"sample")
    receipt = tmp_path / "snapshot.json"
    receipt.write_text(json.dumps({"files": ss.hashes({p: tmp_path / p for p in paths.values()})}))
    checksum = ss.digest(receipt)
    if bad == "receipt":
        receipt.write_text("{}")
    elif bad in ("verified", "tracking"):
        (tmp_path / paths[bad]).unlink()
    else:
        (tmp_path / paths[bad]).write_bytes(b"corrupt")
    dest = tmp_path / "new"
    with pytest.raises(ValueError, match="mismatch|Damaged"):
        ss.restore(tmp_path, dest, checksum)
    assert not dest.exists()


def test_existing_destination_not_replaced(tmp_path):
    with pytest.raises(FileExistsError):
        ss.backup(tmp_path, tmp_path)
    with pytest.raises(FileExistsError):
        ss.restore(tmp_path, tmp_path, "bad")


@pytest.mark.parametrize("suffix", ["quarantine", "corrections"])
def test_news_assets_verified(tmp_path, suffix):
    from app.fed_feed import _archive

    db = Database(tmp_path / ss.DB)
    for directory in (ss.SEC, ss.FILES, ss.INDEX):
        (tmp_path / directory).mkdir(parents=True)
    _archive(db, {"saved": "trial"}, suffix=suffix)
    (archive,) = ss.inventory(tmp_path).values()
    assert archive.parent.name == ss.DB + "." + suffix
    archive.write_bytes(b"broken")
    with pytest.raises(ValueError, match="Damaged news archive"):
        ss.inventory(tmp_path)


def test_incomplete_backup_not_published(tmp_path):
    db = Database(tmp_path / ss.DB)
    with pytest.raises(ValueError, match="Missing"):
        ss.backup(db.path.parent, tmp_path / "incomplete")
    assert not (tmp_path / "incomplete").exists()


def test_cold_backup_is_not_current_ledger(tmp_path):
    db = Database(tmp_path / ss.DB)
    (tmp_path / "snapshot.json").write_text("{}")
    with pytest.raises(sp.UsageBlocked):
        call(db)
