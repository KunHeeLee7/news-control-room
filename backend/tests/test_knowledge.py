"""Small invented texts for offline CI. The original 10-K is never part of the test tree."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from threading import Barrier

import pytest

from app import company_knowledge as ck
from app.db import Database, stamp
from app.filing_index import FilingIndex, IndexUnavailable
from app.vectors import default_folder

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


# 2.4 uses real local Chroma collections with synthetic, explicitly supplied embeddings.
MODEL = "fixture-3d"
Q = [1, 0, 0]


def fixed(text):
    if text == ORIGINAL[-1][1]:
        return [0.8, 0.6, 0]
    if text == CORRECTED[-1][1]:
        return Q
    return [0, 0, 1]


def register_other(db, *, company="other", doc="other-filing", when=ck.ACCEPTED, parts=ORIGINAL):
    data = ck._encode(parts)
    digest = hashlib.sha256(data).hexdigest()
    ck._store(ck._snapshot(db, digest), data)
    with db.transaction(True) as c:
        if company != ck.COMPANY:
            c.execute(
                "INSERT INTO companies(company_id,ticker,name_ko,name_en) VALUES (?,?,?,?)",
                (company, company.upper(), "다른 기업", "Other"),
            )
        c.execute(
            "INSERT INTO company_documents VALUES (?,1,?,?,?,?)",
            (doc, company, "https://example.org/other", stamp(when), digest),
        )


@pytest.fixture
def idx(db, source):
    ck.import_fy23(db, source)
    instance = FilingIndex(db, model=MODEL, dimension=3)
    try:
        yield instance
    finally:
        instance.close()


def search(idx, when=ck.ACCEPTED, company=ck.COMPANY, limit=1):
    return idx.search(Q, company_id=company, event_at=when, limit=limit)


def test_separate_collection_repeated_news_and_persistence(db, source):
    original = ck.import_fy23(db, source)
    idx = FilingIndex(db, model=MODEL, dimension=3)
    try:
        assert idx.collection.name == "company_knowledge"
        assert idx.path != default_folder(db.path)
        assert idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=fixed) == 3
        before = idx.collection.get(include=["documents", "metadatas"])
        assert (
            idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=lambda _: pytest.fail("re-embedded")) == 0
        )
        assert idx.collection.count() == 3
        for _ in range(10):
            assert search(idx) == [original[-1]]
        after = idx.collection.get(include=["documents", "metadatas"])
        for key in ("ids", "metadatas", "documents"):
            assert before[key] == after[key]
        assert counts(db) == (1, 1, 0)
    finally:
        idx.close()
    reopened = FilingIndex(db, model=MODEL, dimension=3)
    try:
        assert search(reopened) == [original[-1]]
    finally:
        reopened.close()
    for model, dim in [(MODEL, 4), ("different", 3)]:
        with pytest.raises(ValueError, match="configuration"):
            FilingIndex(db, model=model, dimension=dim)


def test_filter_before_top_k_with_stronger_foreign_and_future_hits(idx, db):
    register_other(db)
    future = "2023-02-24T22:23:43.000001Z"
    register_other(db, company=ck.COMPANY, doc="future", when=future)
    idx.index_version("other", "other-filing", 1, embed=lambda _: Q)
    idx.index_version(ck.COMPANY, "future", 1, embed=lambda _: Q)
    idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=fixed)
    assert search(idx, when="2023-02-24T22:23:42.999999Z") == []
    assert search(idx, company="unknown") == []
    assert search(idx, company="other")[0].company_id == "other"
    assert search(idx, when="2023-02-25T07:23:43+09:00")[0].part_id == "risk-01"
    assert search(idx, when=future)[0].document_id == "future"
    assert {p.document_id for p in search(idx, when=future, limit=10)} == {ck.DOC_ID, "future"}
    assert idx.collection.count() == 9


def test_correction_timeline_and_vector_reuse(idx, db):
    idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=fixed)
    update(db)
    with pytest.raises(IndexUnavailable):
        search(idx, when=LATER)
    seen = []

    def collect(text):
        seen.append(text)
        return fixed(text)

    assert idx.index_version(ck.COMPANY, ck.DOC_ID, 2, embed=collect) == 3
    assert seen == ["Corrected risk."]
    assert idx.collection.count() == 6
    old = search(idx, when="2023-03-20T11:59:59.999999Z", limit=10)
    new = search(idx, when=LATER, limit=10)
    assert len(old) == len(new) == 3
    assert all(p.document_version == 1 and p.url == ck.URL for p in old)
    assert all(p.document_version == 2 and p.url == NEW_URL for p in new)
    assert old[0].text == "Example risk."
    assert new[0].text == "Corrected risk."


def test_partial_batch_hidden_and_retry_resumes(idx, db):
    parts = tuple(("Item 1", f"item {i}") for i in range(34)) + (("Item 1A", "risk"),)
    register_other(db, parts=parts)

    def fail(text):
        if text == "item 32":
            raise TimeoutError
        return Q

    with pytest.raises(TimeoutError):
        idx.index_version("other", "other-filing", 1, embed=fail)
    assert idx.collection.count() == 32
    with pytest.raises(IndexUnavailable):
        search(idx, company="other")
    seen = []

    def finish(text):
        seen.append(text)
        return Q

    assert idx.index_version("other", "other-filing", 1, embed=finish) == 3
    assert seen == ["item 32", "item 33", "risk"]
    assert len(search(idx, company="other", limit=5)) == 5


def test_validation_and_no_query_write(idx):
    for vector in ([0, 0, 0], [1, 0], [True, 1, 0], [1, 0, float("inf")], [float("nan"), 1, 1]):
        with pytest.raises(ValueError):
            idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=lambda _, value=vector: value)
        with pytest.raises(ValueError):
            idx.search(vector, company_id=ck.COMPANY, event_at=ck.ACCEPTED)
    for when in ("", "2023-02-25", None, "invalid"):
        with pytest.raises(ValueError):
            search(idx, when=when)
    for limit in (0, 101, True):
        with pytest.raises(ValueError):
            search(idx, limit=limit)
    with pytest.raises(LookupError):
        idx.index_version("other", ck.DOC_ID, 1, embed=fixed)
    assert idx.collection.count() == 0


def test_tampered_evidence_is_not_returned(idx, db):
    idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=fixed)
    ref = idx.collection.get(where={"part_id": "risk-01"}, include=["metadatas"])
    idx.collection.update(ids=ref["ids"], metadatas=[{"url": "https://example.org/false"}])
    with pytest.raises(IndexUnavailable):
        search(idx)
    assert idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=fixed) == 1
    assert search(idx)[0].url == ck.URL
    (path,) = db.path.parent.rglob("*.sqlite3.filings/*.json")
    path.write_bytes(b"damaged")
    with pytest.raises(IndexUnavailable):
        search(idx)


def test_late_correction_while_searching(idx, db, monkeypatch):
    idx.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=fixed)
    query = idx.collection.query

    def race(**kwargs):
        result = query(**kwargs)
        update(db)
        return result

    monkeypatch.setattr(idx.collection, "query", race)
    with pytest.raises(IndexUnavailable):
        search(idx, when=LATER)


def test_large_cluster_does_not_hide_isolated_exact_hit_after_reopen(db):
    # Regression: a dense group of near-duplicates used to displace the exact match after reopening.
    parts = tuple(("Item 1", str(i)) for i in range(288)) + (("Item 1A", "isolated"),)
    register_other(db, parts=parts)

    def vector(text):
        return Q if text == "isolated" else [0, 1, int(text) / 288]

    for attempt in range(3):
        index = FilingIndex(db, model=MODEL, dimension=3)
        try:
            assert index.index_version("other", "other-filing", 1, embed=vector) == (
                0 if attempt else 289
            )
            assert search(index, company="other", limit=5)[0].text == "isolated"
            assert index.collection.count() == 289
        finally:
            index.close()


def test_can_index_corrected_version_first(idx, db):
    update(db)
    assert idx.index_version(ck.COMPANY, ck.DOC_ID, 2, embed=fixed) == 3
    assert search(idx, when=LATER)[0].document_version == 2
    with pytest.raises(IndexUnavailable):
        search(idx, when=ck.ACCEPTED)
