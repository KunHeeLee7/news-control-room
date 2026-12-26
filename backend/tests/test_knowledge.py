"""Small invented texts for offline CI. The original 10-K is never part of the test tree."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from threading import Barrier

import pytest

from app import company_knowledge as ck
from app.db import Database, stamp

ORIGINAL = (
    ("Item 1", "Example business continues across pages."),
    ("Item 1", "A second activity."),
    ("Item 1A", "Example risk."),
)
CORRECTED = (*ORIGINAL[:2], ("Item 1A", "Corrected risk."))
NEW_URL = ck.URL.replace("000104581023000017", "000104581023999999")
LATER = "2023-03-20T08:00:00-04:00"


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "demo.sqlite3", demo=True)


@pytest.fixture
def source(tmp_path, monkeypatch):
    rows = [
        ck.START,
        "Heading",
        "Example business",
        "4",
        "Table of Contents",
        "continues across pages.",
        "A second activity.",
        ck.RISK,
        "Example risk.",
    ]
    layout = {
        "sha256": hashlib.sha256(" ".join(rows).encode()).hexdigest(),
        "row_lengths": [len(x) for x in rows],
        "risk_start": 7,
        "skip": [0, 1, 7],
        "continuations": [5],
        "snapshot_sha256": hashlib.sha256(ck._encode(ORIGINAL)).hexdigest(),
    }
    path = tmp_path / "layout.json"
    path.write_text(json.dumps(layout), encoding="utf-8")
    monkeypatch.setattr(ck, "LAYOUT", path)
    return "\n".join([ck.START, "contents", *rows, ck.END, "ignored"])


def update(db, **changes):
    fields = {"version": 2, "published_at": LATER, "url": NEW_URL, "parts": CORRECTED}
    ck.register_version(db, **(fields | changes))


def counts(db):
    with db.transaction() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        return tuple(
            c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("companies", "company_documents", "model_calls")
        )


def test_layout_packaged_without_original():
    layout = json.loads(ck.LAYOUT.read_text(encoding="utf-8"))
    assert len(layout["row_lengths"]) == 407
    assert sum(layout["row_lengths"]) + 406 == 140779
    assert layout["risk_start"] == 170
    assert len(layout["skip"]) == len(set(layout["skip"])) == 45
    assert not set(layout["skip"]) & set(layout["continuations"])
    assert all(len(layout[k]) == 64 for k in ("sha256", "snapshot_sha256"))


def test_metadata_and_idempotent_import(db, source):
    one = ck.import_fy23(db, source)
    assert one == ck.import_fy23(db, source.replace(" ", " \n\t"))
    assert one == ck.load_version(Database(db.path, demo=True), 1)
    assert counts(db) == (1, 1, 0)
    assert [(p.section, p.text) for p in one] == list(ORIGINAL)
    assert [p.part_id for p in one] == ["business-01", "business-02", "risk-01"]
    assert asdict(one[-1]) == {
        "company_id": "nvda",
        "ticker": "NVDA",
        "document_id": "nvda-fy23",
        "document_version": 1,
        "part_id": "risk-01",
        "published_at": "2023-02-24T22:23:43.000000Z",
        "section": "Item 1A",
        "text": "Example risk.",
        "url": ck.URL,
    }
    assert all(p.url == ck.URL and p.published_at == stamp(ck.ACCEPTED) for p in one)
    assert len(list(db.path.parent.rglob("*.sqlite3.filings/*.json"))) == 1


def test_concurrent_same_source(db, source):
    barrier = Barrier(2, timeout=10)

    def load(worker):
        barrier.wait()
        return ck.import_fy23(worker, source)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(load, [db, Database(db.path, demo=True)])
    assert first == second
    assert counts(db) == (1, 1, 0)


@pytest.mark.parametrize("remove", [ck.START, ck.RISK, ck.END, "Example risk.", "4"])
def test_missing_or_changed_input_is_not_registered(db, source, remove):
    with pytest.raises(ValueError):
        ck.import_fy23(db, source.replace(remove, ""))
    assert counts(db) == (0, 0, 0)


def test_corrections_never_overwrite_previous_version(db, source):
    old = ck.import_fy23(db, source)
    update(db)
    update(db)
    reopened = Database(db.path, demo=True)
    assert ck.load_version(reopened, 1) == old == ck.import_fy23(reopened, source)
    new = ck.load_version(reopened, 2)
    assert [(p.section, p.text) for p in new] == list(CORRECTED)
    assert all(
        p.url == NEW_URL and p.document_version == 2 and p.published_at == stamp(LATER) for p in new
    )
    assert counts(db) == (1, 2, 0)
    with pytest.raises(LookupError):
        ck.load_version(db, 3)
    with pytest.raises(ValueError, match="Conflicting"):
        update(db, parts=ORIGINAL)
    assert ck.load_version(db, 2) == new


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"version": 0},
        {"version": 3},
        {"version": 1},
        {"published_at": "2023-02-23T10:12:00Z"},
        {"published_at": ck.ACCEPTED},
        {"published_at": "2023-02-25"},
        {"published_at": ""},
        {"parts": ORIGINAL},
        {"url": ck.URL},
        {"url": "https://example.org/not-sec.htm"},
        {"url": NEW_URL.replace("1045810/", "0000001/")},
        {"parts": ()},
        {"parts": ORIGINAL[:2]},
        {"parts": (("Item 1", " "), ORIGINAL[-1])},
        {"parts": tuple(reversed(ORIGINAL))},
    ],
)
def test_invalid_correction_does_not_change_original(db, source, change):
    old = ck.import_fy23(db, source)
    with pytest.raises(ValueError):
        update(db, **change)
    assert counts(db) == (1, 1, 0)
    assert ck.load_version(db, 1) == old


def test_disk_failure_rolls_back(db, source, monkeypatch):
    def fail(*args):
        raise OSError("full")

    monkeypatch.setattr(ck.os, "replace", fail)
    with pytest.raises(OSError):
        ck.import_fy23(db, source)
    assert counts(db) == (0, 0, 0)
    assert not list(db.path.with_name(db.path.name + ".filings").iterdir())


def test_wrong_company_is_rejected(db, source):
    with db.transaction(True) as c:
        c.execute(
            "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES('nvda','OTHER','가','A')"
        )
    with pytest.raises(ValueError, match="Company mismatch"):
        ck.import_fy23(db, source)
    assert counts(db) == (1, 0, 0)


def test_snapshot_damage_and_rebuild(db, source):
    one = ck.import_fy23(db, source)
    (path,) = db.path.parent.rglob("*.sqlite3.filings/*.json")
    path.write_bytes(b"broken")
    with pytest.raises(ValueError, match="Damaged"):
        ck.load_version(db, 1)
    with pytest.raises(ValueError, match="Damaged"):
        ck.import_fy23(db, source)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        ck.load_version(db, 1)
    assert ck.import_fy23(db, source) == one


def test_read_only_verification_does_not_create_data(tmp_path, monkeypatch):
    import sys

    path = tmp_path / "missing.sqlite3"
    monkeypatch.setattr(ck, "DEMO_PATH", path)
    monkeypatch.setattr(sys, "argv", ["company_knowledge"])
    with pytest.raises(SystemExit) as error:
        ck.main()
    assert error.value.code == 2 and not path.exists()
