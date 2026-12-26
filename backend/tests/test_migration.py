"""v1 upgrade rehearsal. Every database below lives under pytest's tmp_path."""

import sqlite3
from contextlib import closing

import pytest

from app import snapshots
from app.db import Database, time_of
from app.seed_demo import seed

T = time_of("2026-12-26T07:00:00+09:00")


def contents(db):
    with db.transaction() as c:
        tables = {row[0] for row in c.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        assert tables == set(snapshots.V1_TABLES)
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        return {
            table: [tuple(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in snapshots.V1_TABLES
        }


def test_restore_demo_after_source_changes(tmp_path):
    db = seed(tmp_path / "시연 원본.sqlite3", T)
    backup = tmp_path / "백업 #1.sqlite3"
    original = contents(db)
    assert len(original["events"]) == 5
    assert db.backup(backup) == {name: len(rows) for name, rows in original.items()}
    with db.transaction(write=True) as c:
        c.execute("UPDATE events SET title_ko='after backup'")
    restored = Database.restore(backup, tmp_path / "복구.sqlite3", demo=True)
    assert contents(restored) == original
    assert contents(db) != original
    assert contents(Database(backup, demo=True)) == original


def test_backup_includes_committed_wal_only(tmp_path):
    db = Database(tmp_path / "live.db")
    with closing(sqlite3.connect(db.path, isolation_level=None)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute(
            "INSERT INTO sources(name,kind,feed_url,interval_min) "
            "VALUES ('BIS','official','https://example.org/bis',1)"
        )
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE sources SET name='not committed'")
        assert (tmp_path / "live.db-wal").stat().st_size > 0
        db.backup(tmp_path / "backup.db")
        writer.rollback()
    restored = Database.restore(tmp_path / "backup.db", tmp_path / "restored.db")
    assert contents(restored) == contents(db)
    with restored.transaction() as c:
        assert c.execute("SELECT name FROM sources").fetchone()[0] == "BIS"


@pytest.mark.parametrize("demo", [True, False])
def test_mode_mismatch_before_output(tmp_path, demo):
    db = Database(tmp_path / "source.db", demo=demo)
    before = db.path.read_bytes()
    output = tmp_path / "wrong.db"
    with pytest.raises(ValueError, match="mismatch"):
        Database.restore(db.path, output, demo=not demo)
    with pytest.raises(ValueError, match="mismatch"):
        Database(db.path, demo=not demo)
    assert db.path.read_bytes() == before
    assert not output.exists()


@pytest.mark.parametrize(
    "sql",
    [
        "PRAGMA application_id=77",
        "PRAGMA user_version=999",
        "PRAGMA user_version=0",
        "DROP TABLE event_versions",
        "ALTER TABLE events ADD COLUMN unknown TEXT",
        "DELETE FROM service_state",
    ],
)
def test_refuse_unrecognized_db_before_writing(tmp_path, sql):
    db = Database(tmp_path / "source.db")
    with db.transaction(write=True) as c:
        c.execute(sql)
    before = db.path.read_bytes()
    output = tmp_path / "copy.db"
    with pytest.raises(ValueError):
        db.backup(output)  # Recheck even if the Database object was created earlier.
    with pytest.raises(ValueError):
        Database.restore(db.path, output)
    with pytest.raises(ValueError):
        Database(db.path)
    assert db.path.read_bytes() == before
    assert not output.exists()


def test_restore_never_initializes_input(tmp_path):
    src = tmp_path / "absent.db"
    dst = tmp_path / "out.db"
    with pytest.raises(FileNotFoundError):
        Database.restore(src, dst)
    assert not src.exists()
    src.touch()
    with pytest.raises(ValueError):
        Database.restore(src, dst)
    assert src.stat().st_size == 0
    src.write_bytes(b"not a SQLite database")
    with pytest.raises(sqlite3.DatabaseError):
        Database.restore(src, dst)
    assert src.read_bytes() == b"not a SQLite database"
    assert not dst.exists()


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_restore_preserves_existing_files(tmp_path, suffix):
    db = Database(tmp_path / "source.db")
    path = tmp_path / ("other.db" + suffix)
    path.write_bytes(b"do not overwrite")
    with pytest.raises(FileExistsError):
        Database.restore(db.path, tmp_path / "other.db")
    assert path.read_bytes() == b"do not overwrite"
    if suffix:
        assert not (tmp_path / "other.db").exists()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("DELETE FROM model_calls", "Row count"),
        ("UPDATE events SET revision=2", "revision"),
        ("UPDATE event_versions SET revision=2, action='update'", "revision"),
        ("UPDATE articles SET source_id=99999", "foreign key"),
    ],
)
def test_failed_verification_is_not_published(tmp_path, monkeypatch, change, reason):
    db = seed(tmp_path / "source.db", T)
    with db.transaction(write=True) as c:
        c.execute(
            "INSERT INTO model_calls(request_id,quota_scope,model,task,started_at) "
            "VALUES ('one','test','fake','test','2026-12-26T00:00:00Z')"
        )
    before = contents(db)
    verify = snapshots._verify_copy

    def damaged_copy(src, dst, *, demo):
        with dst:
            dst.execute(change)
        return verify(src, dst, demo=demo)

    monkeypatch.setattr(snapshots, "_verify_copy", damaged_copy)
    with pytest.raises(ValueError, match=reason):
        db.backup(tmp_path / "out.db")
    assert not (tmp_path / "out.db").exists()
    assert not list(tmp_path.glob(".ncr-copy-*"))
    assert contents(db) == before


def test_destination_created_during_verification(tmp_path, monkeypatch):
    db = Database(tmp_path / "source.db")
    target = tmp_path / "restore.db"
    verify = snapshots._verify_copy

    def competing_writer(*args, **kwargs):
        result = verify(*args, **kwargs)
        target.write_bytes(b"concurrent file")
        return result

    monkeypatch.setattr(snapshots, "_verify_copy", competing_writer)
    with pytest.raises(FileExistsError):
        Database.restore(db.path, target)
    assert target.read_bytes() == b"concurrent file"
    assert not list(tmp_path.glob(".ncr-copy-*"))
