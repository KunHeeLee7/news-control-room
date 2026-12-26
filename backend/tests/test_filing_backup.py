"""Check the evidence users actually see, with no index, model or external service."""

import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from match_cases import make_db, register
from test_briefings import save_result
from test_migration import contents, v1

from app import filing_backup, snapshots
from app.db import Database
from app.filing_backup import copy_bundle
from app.main import create_app

CHECK = ("rule", "CHIP")
QUESTION = {"event_id": "rule", "ticker": "CHIP", "question": "왜 관련이 있어?"}


@pytest.fixture
def db(tmp_path):
    source = make_db(tmp_path)
    save_result(source, parts=("risk-01", "business-01"))
    return source


def evidence(db, *, missing=False):
    with TestClient(create_app(db)) as client:
        assert client.get("/health").json() == {
            "status": "ok",
            "mode": "demo",
            "filing_search": "not_configured",
        }
        assert client.get("/events/rule").status_code == 200
        feed = client.get("/briefings?tickers=CHIP").json()
        response = client.post("/ask", json=QUESTION)
        if missing:
            assert feed["analysis_status"] == "unavailable" and not feed["items"]
            assert response.status_code == 503
            return
        assert feed["analysis_status"] == "ready" and len(feed["items"]) == 1
        refs = feed["items"][0]["matches"][0]["evidence"]
        assert response.status_code == 200
        data = response.json()
        assert data["answer_status"] == "answered" and data["evidence"] == refs
        assert len(refs) == 2 and refs[1]["part_id"] == "risk-01"
        return refs


def test_sqlite_only_is_healthy_but_does_not_restore_evidence(db, tmp_path):
    evidence(db)
    backup = tmp_path / "only.sqlite3"
    db.backup(backup)
    restored = Database.restore(backup, tmp_path / "new.sqlite3", demo=True)
    assert contents(restored) == contents(db)
    evidence(restored, missing=True)


def test_restored_pair_works_after_source_and_backup_move(db, tmp_path):
    expected = evidence(db)
    old = contents(db)
    backup = copy_bundle(db.path, tmp_path / "별도 백업", demo=True, check=CHECK)
    folder(db.path).rename(tmp_path / "source-offline")
    db.path.rename(tmp_path / "offline.sqlite3")
    target = copy_bundle(backup, tmp_path / "복구", restore=True, demo=True, check=CHECK)
    backup.parent.rename(tmp_path / "backup-offline")
    restored = Database(target, demo=True)
    assert contents(restored) == old
    assert evidence(restored) == expected


def folder(path):
    return path.with_name(path.name + ".filings")


def test_registered_versions_only_and_shared_content(db, tmp_path):
    register(db, version=2, when="2024-01-15T00:00:00Z")
    register(db, doc="copy")
    register(db, company="cars", doc="auto")
    (folder(db.path) / "unrelated.json").write_bytes(b"not a filing")
    before = contents(db)
    backup = copy_bundle(db.path, tmp_path / "bundle", demo=True, check=CHECK)
    # A correction committed after the backup must not appear in the restored snapshot.
    register(db, version=3, when="2025-01-15T00:00:00Z")
    copy = copy_bundle(backup, tmp_path / "restore", demo=True, restore=True, check=CHECK)
    restored = Database(copy, demo=True)
    assert contents(restored) == before
    assert len(before["company_documents"]) == 4
    files = list(folder(copy).iterdir())
    assert len(files) == 3 and all(f.name != "unrelated.json" for f in files)
    for f in files:
        assert f.read_bytes() == (folder(db.path) / f.name).read_bytes()
    evidence(restored)


@pytest.mark.parametrize("restore", [True, False])
@pytest.mark.parametrize("fault", ["missing", "corrupt", "swapped", "directory"])
def test_bad_uncited_version_fails_without_publishing(db, tmp_path, restore, fault):
    extra = register(db, version=2, when="2024-01-15T00:00:00Z")
    source = copy_bundle(db.path, tmp_path / "backup", demo=True) if restore else db.path
    bad = folder(source) / extra.name
    if fault == "missing":
        bad.unlink()
    elif fault == "corrupt":
        bad.write_bytes(b"[]")
    elif fault == "swapped":
        bad.write_bytes(next(f for f in folder(source).iterdir() if f != bad).read_bytes())
    else:
        bad.unlink()
        bad.mkdir()
    # The cited v1 still works. Checking the card alone would miss the broken v2.
    evidence(Database(source, demo=True))
    dest = tmp_path / "new"
    with pytest.raises(ValueError, match="filing"):
        copy_bundle(source, dest, demo=True, restore=restore, check=CHECK)
    assert not dest.exists() and not list(tmp_path.glob(".ncr-filings-*"))
    assert source.is_file()


@pytest.mark.parametrize("digest", ["../wrong", "0" * 64, "a" * 63, "A" * 64, b"a" * 64])
def test_invalid_database_reference_is_never_copied(db, tmp_path, digest):
    with db.transaction(True) as c:
        c.execute("UPDATE company_documents SET content_hash=?", (digest,))
    with pytest.raises(ValueError):
        copy_bundle(db.path, tmp_path / "new", demo=True)
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize("issue", ["wrong-event", "unknown-ticker", "missing-part", "pending"])
def test_check_requires_a_visible_card_for_selected_event(db, tmp_path, issue):
    check = CHECK
    if issue == "wrong-event":
        check = ("other", "CHIP")
    elif issue == "unknown-ticker":
        check = ("rule", "OTHER")
    elif issue == "missing-part":
        with db.transaction(True) as c:
            c.execute("UPDATE match_evidence SET part_id='risk-99' WHERE evidence_rank=2")
    else:
        register(db, version=2)
    backup = copy_bundle(db.path, tmp_path / "backup", demo=True)
    with pytest.raises(ValueError, match="two sources"):
        copy_bundle(backup, tmp_path / "new", demo=True, restore=True, check=check)
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize("kind", ["file", "empty", "nonempty", "late"])
def test_no_replacement_even_if_target_created_during_check(db, tmp_path, kind, monkeypatch):
    dest = tmp_path / "existing"
    marker = dest if kind == "file" else dest / "keep"

    def create(*args):
        if kind != "file":
            dest.mkdir()
        if kind != "empty":
            marker.write_bytes(b"original")

    if kind == "late":
        monkeypatch.setattr(filing_backup, "_check_demo", create)
    else:
        create()
    with pytest.raises(FileExistsError):
        copy_bundle(db.path, dest, demo=True, check=CHECK)
    if kind == "empty":
        assert not list(dest.iterdir())
    else:
        assert marker.read_bytes() == b"original"
    evidence(db)


def test_wrong_mode_missing_input_and_legacy_source(tmp_path, db):
    missing = tmp_path / "absent.db"
    dest = tmp_path / "new"
    with pytest.raises(FileNotFoundError):
        copy_bundle(missing, dest)
    assert not missing.exists()
    with pytest.raises(ValueError, match="mismatch"):
        copy_bundle(db.path, dest)
    with pytest.raises(ValueError, match="requires --demo"):
        copy_bundle(db.path, dest, check=CHECK)
    legacy = v1(tmp_path / "legacy.db")
    with pytest.raises(ValueError, match="v1"):
        copy_bundle(legacy.path, dest, demo=True)
    assert len(contents(legacy)) == 7 and not dest.exists()


def test_live_wal_keeps_only_committed_versions(tmp_path):
    source = Database(tmp_path / "live.db")
    register(source)
    with closing(sqlite3.connect(source.path, isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE company_documents SET content_hash='uncommitted'")
        backup = copy_bundle(source.path, tmp_path / "backup")
        writer.rollback()
    restored = copy_bundle(backup, tmp_path / "copy", restore=True)
    assert contents(Database(restored)) == contents(source)
    assert len(list(folder(restored).iterdir())) == 1


def test_empty_v2_keeps_version_and_never_claims_evidence(tmp_path):
    old = v1(tmp_path / "legacy.db")
    with closing(sqlite3.connect(old.path)) as conn:
        conn.executescript(snapshots.V2_SQL.read_text("utf8"))
        conn.execute("PRAGMA user_version=2")
    path = copy_bundle(old.path, tmp_path / "copy", demo=True)
    assert contents(Database(path, demo=True)) == contents(old)
    assert not folder(path).exists()
    with pytest.raises(ValueError, match="two sources"):
        copy_bundle(path, tmp_path / "restore", restore=True, demo=True, check=CHECK)


def test_snapshot_references_cannot_drift_during_copy(db, tmp_path, monkeypatch):
    old = contents(db)
    original = filing_backup.copy_verified

    def register_after_snapshot(*args, **kwargs):
        counts = original(*args, **kwargs)
        register(db, version=2, when="2024-01-15T00:00:00Z")
        return counts

    monkeypatch.setattr(filing_backup, "copy_verified", register_after_snapshot)
    out = copy_bundle(db.path, tmp_path / "new", demo=True, check=CHECK)
    assert contents(Database(out, demo=True)) == old
    assert len(list(folder(out).iterdir())) == 1
    assert len(list(folder(db.path).iterdir())) == 2


def test_cli_reports_file_only_and_fails_on_invalid_check(db, tmp_path, monkeypatch, capsys):
    args = ["filing_backup", "backup", str(db.path), str(tmp_path / "backup"), "--demo"]
    monkeypatch.setattr("sys.argv", args)
    filing_backup.main()
    assert "evidence=not_checked" in capsys.readouterr().out
    backup = tmp_path / "backup" / "backup.sqlite3"
    dest = tmp_path / "new"
    args = ["filing_backup", "restore", str(backup), str(dest), "--demo", "--check", "bad", "CHIP"]
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit) as exit_info:
        filing_backup.main()
    assert exit_info.value.code == 1 and "restore failed" in capsys.readouterr().err
    assert not dest.exists()
    args[-2] = "rule"
    filing_backup.main()
    assert "evidence=2" in capsys.readouterr().out
    assert evidence(Database(dest / "restored.sqlite3", demo=True)) == evidence(db)


def test_digest_alone_cannot_validate_empty_paragraphs(db, tmp_path):
    import hashlib

    raw = b"[]"
    digest = hashlib.sha256(raw).hexdigest()
    (folder(db.path) / (digest + ".json")).write_bytes(raw)
    with db.transaction(True) as c:
        c.execute("UPDATE company_documents SET content_hash=?", (digest,))
    with pytest.raises(ValueError, match="Invalid filing snapshot"):
        copy_bundle(db.path, tmp_path / "new", demo=True)
    assert not (tmp_path / "new").exists()
