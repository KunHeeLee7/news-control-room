"""v1 through v4 upgrade rehearsal. Every database below lives under pytest's tmp_path."""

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
        version = snapshots.validate(c, demo=db.demo)
        assert tables == set(snapshots.TABLES[version])
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        return {
            table: [tuple(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in tables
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


@pytest.mark.parametrize("demo", [False, True])
def test_fresh_v4_reopen(tmp_path, demo):
    db = Database(tmp_path / "new.db", demo=demo)
    original = contents(db)
    with db.transaction() as c:
        assert snapshots.validate(c, demo=demo) == 4
    assert len(original) == 11
    assert set(original) - set(snapshots.V1_TABLES) == {
        "companies",
        "company_documents",
        "event_companies",
        "match_evidence",
    }
    assert not db.upgrade()
    assert contents(Database(db.path, demo=demo)) == original


def v1(path, demo=True):
    # Use the original SQL, independent of the current Database initializer.
    with closing(sqlite3.connect(path)) as c, c:
        c.executescript(snapshots.V1_SQL.read_text(encoding="utf-8"))
        if demo:
            c.execute("UPDATE service_state SET mode='demo'")
        c.execute(
            "INSERT INTO model_calls(request_id,quota_scope,model,task,started_at) "
            "VALUES ('one','test','fake','test','2026-12-26T00:00:00Z')"
        )
    return seed(path, T) if demo else Database(path)


@pytest.mark.parametrize("demo", [False, True])
def test_upgrade_only_restored_copy(tmp_path, demo):
    original = v1(tmp_path / "original.db", demo)
    before = contents(original)
    assert len(before) == 7
    backup = tmp_path / "v1.db"
    assert original.backup(backup) == {name: len(rows) for name, rows in before.items()}
    db = Database.restore(backup, tmp_path / "restored.db", demo=demo)
    assert contents(db) == before
    assert db.upgrade()
    after = contents(db)
    assert len(after) == 11
    assert {name: after[name] for name in before} == before
    assert all(not after[t] for t in after.keys() - before.keys())
    assert not db.upgrade()
    assert contents(Database(db.path, demo=demo)) == after
    assert contents(original) == contents(Database(backup, demo=demo)) == before


@pytest.mark.parametrize("fail_at", ["event_companies", "integrity_check"])
def test_upgrade_rollback_then_retry(tmp_path, monkeypatch, fail_at):
    db = v1(tmp_path / "v1.db")
    original = contents(db)
    connect = db._connect
    created = []

    def block(action, name, arg, *unused):
        if action == sqlite3.SQLITE_CREATE_TABLE:
            created.append(name)
            if name == fail_at:
                return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_PRAGMA and name == fail_at:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def restricted():
        c = connect()
        c.set_authorizer(block)
        return c

    with monkeypatch.context() as patch:
        patch.setattr(db, "_connect", restricted)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            db.upgrade()
    assert created[:2] == ["companies", "company_documents"]
    if fail_at == "integrity_check":
        assert created[-2:] == ["match_evidence", "articles_v4"]
    reopened = Database(db.path, demo=True)
    assert contents(reopened) == original
    assert len(original) == 7
    assert reopened.upgrade()
    assert len(contents(reopened)) == 11


def test_upgrade_rechecks_mode_and_schema(tmp_path):
    db = v1(tmp_path / "v1.db", demo=False)
    with db.transaction(write=True) as c:
        c.execute("UPDATE service_state SET mode='demo'")
    with pytest.raises(ValueError, match="mismatch"):
        db.upgrade()
    with db.transaction(write=True) as c:
        c.execute("PRAGMA user_version=2")
    with pytest.raises(ValueError, match="schema"):
        db.upgrade()


def test_v2_evidence_bound_to_event_company_and_version(tmp_path):
    db = seed(tmp_path / "demo.db", T)
    with db.transaction(write=True) as c:
        first, other = c.execute(
            "SELECT event_id, revision, article_id FROM event_versions ORDER BY event_id LIMIT 2"
        )
        event, revision, article = first
        c.executemany(
            "INSERT INTO companies(company_id, ticker, name_ko, name_en) VALUES (?,?,?,?)",
            [("nvda", "NVDA", "엔비디아", "NVIDIA"), ("aapl", "AAPL", "애플", "Apple")],
        )
        c.executemany(
            "INSERT INTO company_documents(doc_id, document_version, company_id, url, published_at, "
            "content_hash) VALUES (?,?,?,'https://example.org/doc','2023-02-24T22:30:00Z',?)",
            [("n", 1, "nvda", "v1"), ("n", 2, "nvda", "v2"), ("a", 1, "aapl", "v1")],
        )
        match = (
            "INSERT INTO event_companies(event_id,revision,company_id,state,relation) VALUES (?,?,?,?,?)"
        )
        key = (event, revision, "nvda")
        for state, relation in [
            ("done", None),
            ("done", "unknown"),
            ("held", "direct"),
            ("pending", "unrelated"),
            ("failed", "indirect"),
        ]:
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                c.execute(match, (*key, state, relation))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            c.execute(match, (event, 999, "nvda", "pending", None))
        mid = c.execute(match, (*key, "done", "indirect")).lastrowid
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            c.execute(match, (*key, "held", None))
        evidence = (
            "INSERT INTO match_evidence(match_id,event_id,company_id,article_id,doc_id,document_version,"
            "section,part_id) VALUES (?,?,?,?,?,?,'Item 1A',?)"
        )
        for bad in [
            (event, "nvda", other[2], "n", 1),
            (other[0], "nvda", other[2], "n", 1),
            (event, "nvda", article, "a", 1),
            (event, "aapl", article, "a", 1),
            (event, "nvda", article, "n", 3),
        ]:
            with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
                c.execute(evidence, (mid, *bad, "risk-01"))
        pair = (mid, event, "nvda", article, "n", 1)
        c.execute(evidence, (*pair, "risk-01"))
        c.execute(evidence, (*pair, "risk-02"))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            c.execute(evidence, (*pair, "risk-01"))
    before = contents(db)
    assert not db.upgrade()
    assert contents(db) == before
    backup = tmp_path / "v2.db"
    assert db.backup(backup) == {name: len(rows) for name, rows in before.items()}
    assert contents(Database.restore(backup, tmp_path / "restore.db", demo=True)) == before


def test_v1_foreign_key_error_blocks_upgrade(tmp_path):
    db = v1(tmp_path / "bad.db")
    with closing(sqlite3.connect(db.path)) as c, c:
        c.execute("PRAGMA foreign_keys=OFF")
        c.execute("UPDATE articles SET source_id=99999")
    with pytest.raises(ValueError, match="foreign key"):
        db.upgrade()
    with Database(db.path, demo=True).transaction() as c:
        assert snapshots.validate(c, demo=True) == 1
        assert c.execute("PRAGMA foreign_key_check").fetchone() is not None


def test_v3_article_transition_preserves_history_and_recovers(tmp_path, monkeypatch):
    old = v1(tmp_path / "legacy.db")
    with closing(sqlite3.connect(old.path)) as c:
        c.executescript(snapshots.V2_SQL.read_text("utf8"))
        c.executescript(snapshots.V3_SQL.read_text("utf8"))
        c.execute("CREATE INDEX extra_title ON articles(title)")
        c.execute("PRAGMA user_version=3")
    before = contents(old)
    assert before["articles"] and before["event_versions"]
    original = tmp_path / "archive.db"
    old.backup(original)
    copy = Database.restore(original, tmp_path / "new.db", demo=True)

    def reject(conn):
        assert snapshots.validate(conn, demo=True) == 4
        raise RuntimeError("rollback-v4")

    with monkeypatch.context() as m:
        m.setattr(snapshots, "check_integrity", reject)
        with pytest.raises(RuntimeError, match="rollback-v4"):
            copy.upgrade()
    with copy.transaction() as c:
        assert snapshots.validate(c, demo=True) == 3
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert contents(copy) == before
    assert copy.upgrade() and not copy.upgrade()
    assert contents(copy) == before == contents(old)
    with copy.transaction() as c:
        assert snapshots.validate(c, demo=True) == 4
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        snapshots.check_integrity(c)
        assert {"ix_articles_queue", "ix_articles_event", "extra_title"} <= {
            row[1] for row in c.execute("PRAGMA index_list(articles)")
        }
