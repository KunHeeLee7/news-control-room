"""Issue 18: a new annual report replaces the evidence of later news. Judge it again, keep backups."""

import json
from contextlib import closing, nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_annual_setup import AT, html, sample
from test_pipeline import CARD, JUDGE, LABEL, VECTOR, Stub, T, add, rows
from test_sec_watch import event, source

from app import sec_watch as watch
from app import service_snapshot as ss
from app.annual_sync import process
from app.briefings import list_briefings
from app.db import Database, stamp
from app.filing_index import FilingIndex
from app.rngd import RngdError
from app.sec_annual import COMPANIES, Problem, record

OLD = source()
NEW = dict(event(OLD, "10-K", day=190), period="2026-06-30")
PARTIAL = event(NEW, n=98)
CORRECTED = event(OLD, day=195, n=97)
CHANGED = html().replace(b"Product ", b"Revised service ")
RAW = {
    NEW["url"]: CHANGED,
    PARTIAL["url"]: b"Part III only",
    CORRECTED["url"]: CHANGED.replace(b">10-K<", b">10-K/A<"),
}
JUDGMENTS = "SELECT * FROM event_companies ORDER BY match_id"


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A stopped service with one card from before the new report and one from after it."""
    monkeypatch.setattr(ss, "COMPANIES", {"AAPL": COMPANIES["AAPL"]})
    monkeypatch.setattr(ss, "MODEL", "emb")
    monkeypatch.setattr(ss, "DIM", 3)
    home = tmp_path / "home"
    sec = home / ss.SEC
    sec.mkdir(parents=True)
    db = Database(home / ss.DB)
    parts, entry, _ = sample(sec, db)
    record(sec / "manifest.json", {"companies": {"AAPL": dict(entry, status="saved")}})
    path = home / ss.FILES / "tracking" / "AAPL.json"
    record(path, watch.observe("AAPL", [OLD], OLD, {}, AT)[0])
    db.source("Agency", "official", "https://example.org/a", 1)
    stub = Stub()

    def index():
        return closing(FilingIndex(db, model="emb", dimension=3))

    def resume():
        with index() as idx:
            return stub.worker(db, companies=["aapl"], index=idx).resume_one()

    def cards():
        found = list_briefings(db, ["AAPL"])
        links = {item.event_id: item.matches[0].evidence[1].url for item in found.items}
        return found.analysis_status, links

    def backup(name):
        return ss.backup(home, tmp_path / name)

    def find(*new):
        state = json.loads(path.read_text())
        record(path, watch.observe("AAPL", [OLD, *new], OLD, state, AT)[0])

    def prepare(batches=99):
        def embed(texts):
            nonlocal batches
            if not batches:
                raise RngdError("quota_exhausted")
            batches -= 1
            return [VECTOR] * len(texts)

        with index() as idx:
            process(idx, "AAPL", path, RAW.__getitem__, embed)

    ids = []
    with index() as idx:
        idx.index_version("aapl", parts[0].document_id, 1, embed=lambda _: VECTOR)
        worker = stub.worker(db, companies=["aapl"], index=idx)
        for name, when in (("Before", T - timedelta(days=150)), ("After", T)):
            add(db, name, when=when)
            stub.replies.extend([LABEL, CARD, VECTOR, JUDGE])
            ids.append(worker.run_once(now=T)["event_id"])
    stub.requests.clear()
    assert stamp(T - timedelta(days=150)) < NEW["accepted"] < stamp(T)
    return SimpleNamespace(
        home=home,
        sec=sec,
        tracking=path,
        db=db,
        old=parts[0].document_id,
        stub=stub,
        ids=ids,
        index=index,
        cards=cards,
        resume=resume,
        backup=backup,
        find=find,
        prepare=prepare,
    )


@pytest.mark.parametrize("new", [NEW, CORRECTED], ids=["new year", "correction"])
def test_later_news_is_judged_again_and_every_backup_passes(site, tmp_path, new):
    before, after = site.ids
    both = {before: OLD["url"], after: OLD["url"]}
    assert site.cards() == ("ready", both)
    judgments = rows(site.db, JUDGMENTS)

    def waits(stage):
        assert site.cards() == ("partial", {before: OLD["url"]})
        checked = site.backup(stage)
        assert checked["matches"] == 2 and not site.stub.requests
        assert rows(site.db, JUDGMENTS) == judgments
        return checked["documents"], checked["paragraphs"]

    # Found, half indexed, then ready. Only the later card waits, and nothing is asked too early.
    site.find(new)
    assert site.resume() is None and waits("found") == (1, 64)
    with pytest.raises(RngdError):
        site.prepare(batches=1)
    assert site.resume() is None and waits("half") == (2, 64)
    site.prepare()
    assert waits("ready") == (2, 128)

    site.stub.replies.extend([VECTOR, JUDGE])
    assert site.resume()["companies"] == {"aapl": "done"}
    assert site.cards() == ("ready", {before: OLD["url"], after: new["url"]})
    assert rows(site.db, JUDGMENTS)[0] == judgments[0]
    assert rows(site.db, JUDGMENTS)[1][0] == judgments[1][0]
    assert site.resume() is None and len(site.stub.requests) == 2
    receipt = site.backup("judged")["sha256"]
    assert ss.restore(tmp_path / "judged", tmp_path / "restored", receipt)["matches"] == 2


def test_backup_passes_while_a_partial_correction_waits_for_review(site):
    # Nothing is eligible at the release of the last one, though it is finished.
    site.find(NEW, PARTIAL, CORRECTED)
    with pytest.raises(Problem, match="review_partial"):
        site.prepare()
    assert site.backup("copy")["documents"] == 3


@pytest.mark.parametrize(
    ("stage", "damage", "reason"),
    [
        ("ready", "paragraphs", "Damaged filing snapshot"),
        ("half", "new paragraphs", "Damaged filing snapshot"),
        ("ready", "citation", "Missing paragraph"),
        ("ready", "date", "unavailable"),
        ("ready", "original", "SEC raw file changed"),
        ("ready", "new original", "SEC raw file changed"),
        ("half", "new original", "SEC raw file changed"),
        ("ready", "vector", "Incomplete index"),
        ("ready", "tracking", "Search failure"),
        ("ready", "old tracking", "Filing unavailable"),
        ("ready", "no finished filing", "Search failure"),
    ],
)
def test_waiting_judgment_does_not_excuse_damage(site, tmp_path, stage, damage, reason):
    site.find(NEW)
    with pytest.raises(RngdError) if stage == "half" else nullcontext():
        site.prepare(1 if stage == "half" else 99)
    old = f"doc_id='{site.old}'"
    if damage.endswith("paragraphs"):
        which = "NOT " * damage.startswith("new") + old
        ((digest,),) = rows(site.db, f"SELECT content_hash FROM company_documents WHERE {which}")
        (site.home / ss.FILES / (digest + ".json")).write_bytes(b"[]")
    elif damage in ("citation", "date"):
        with site.db.transaction(write=True) as c:
            if damage == "citation":
                c.execute("UPDATE match_evidence SET part_id='risk-99' WHERE event_id=?", site.ids[1:])
            else:
                c.execute(f"UPDATE company_documents SET published_at=? WHERE {old}", (stamp(AT),))
    elif damage == "original":
        next(site.sec.glob("*.htm")).write_bytes(b"changed")
    elif damage == "new original":
        next(site.tracking.parent.glob("*.htm")).write_bytes(b"changed")
    elif damage == "vector":
        with site.index() as idx:
            row = idx.collection.get(where={"document_id": site.old}, limit=1)
            idx.collection.update(ids=row["ids"], embeddings=[[0, 1, 0]])
    else:
        state = json.loads(site.tracking.read_text())
        if damage.endswith("tracking"):
            entry = state["entries"][(OLD if damage.startswith("old") else NEW)["number"]]
            entry["url"] = "https://www.sec.gov/other.htm"
        else:
            for entry in state["entries"].values():
                entry["state"] = "pending"
            with site.db.transaction(write=True) as c:  # Leave no card that could reveal it.
                c.execute("DELETE FROM match_evidence")
                c.execute("DELETE FROM event_companies")
        record(site.tracking, state)
    with pytest.raises(ValueError, match=reason):
        site.backup("copy")
    assert not (tmp_path / "copy").exists()
