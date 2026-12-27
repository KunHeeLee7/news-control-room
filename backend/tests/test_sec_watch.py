"""Offline SEC history and changed-text invariants; never contact the endpoint."""

import json
from contextlib import closing
from datetime import timedelta

import httpx
import pytest
from test_annual_setup import AT, Stub, html, listing, sample

from app import sec_watch as watch
from app.annual_sync import process
from app.company_knowledge import load_version
from app.db import Database, stamp, time_of
from app.filing_index import FilingIndex
from app.rngd import RngdError
from app.sec_annual import Problem, record, url_for


def event(base, kind="10-K/A", day=1, n=99):
    number = f"0000000001-26-{n:06d}"
    return dict(
        base,
        number=number,
        name="changed.htm",
        url=url_for("AAPL", number, "changed.htm"),
        form=kind,
        accepted=stamp(time_of(base["accepted"]) + timedelta(days=day)),
    )


def source():
    return watch.annual_rows("AAPL", listing(), AT)[-1]


def test_duplicate_and_late_arrival():
    base = source()
    a = event(base)
    b = event(base, n=98)
    first, _ = watch.observe("AAPL", [base, a], base, {}, AT)
    second, added = watch.observe("AAPL", [base, b, a], base, first, AT)
    assert added == [b["number"]] and second["last_id"] == a["number"]
    assert second["entries"][b["number"]]["original"] == base["number"]
    assert watch.observe("AAPL", [base, b, a], base, second, AT)[1] == []
    with pytest.raises(Problem, match="history_gap"):
        watch.observe("AAPL", [base, b], base, second, AT)
    with pytest.raises(Problem, match="changed_accession"):
        watch.observe("AAPL", [base, dict(a, name="wrong.htm")], base, first, AT)
    with pytest.raises(Problem, match="missing_original"):
        watch.observe("AAPL", [base, dict(a, period="2026-01-01")], base, {}, AT)
    with pytest.raises(Problem, match="ambiguous_original"):
        watch.observe("AAPL", [base, dict(a, form="10-K")], base, {}, AT)


def test_scan_retry_and_cursor_without_credentials(tmp_path):
    manifest = {
        "companies": {
            k: dict(watch.annual_rows(k, listing(k), AT)[-1], status="saved") for k in ("AAPL", "AMD")
        }
    }
    attempts = []
    failure = [None]

    def respond(req):
        k = "AAPL" if "320193" in req.url.path else "AMD"
        attempts.append(k)
        if k == "AAPL" and failure[0]:
            return httpx.Response(failure[0])
        return httpx.Response(200, json=listing(k))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:

        def scan(day):
            return watch.scan(
                tmp_path,
                manifest,
                client,
                at=AT + timedelta(days=day),
                pause=lambda _: None,
                keys=list(manifest["companies"]),
            )["results"]

        assert len(scan(0)["AAPL"]["added"]) == 1
        before = (tmp_path / "AAPL.json").read_bytes()
        failure[0] = 500
        assert scan(1)["AMD"]["status"] == "ok"
        failure[0] = 429
        assert set(scan(2)) == {"AAPL"}
        assert before == (tmp_path / "AAPL.json").read_bytes()
        failure[0] = None
        assert scan(3)["AAPL"]["added"] == []
    assert len(attempts) == 7


@pytest.fixture
def ready(tmp_path):
    db = Database(tmp_path / "trial.sqlite3")
    parts, _, _ = sample(tmp_path, db)
    base = source()
    path = tmp_path / "trial.sqlite3.filings" / "tracking" / "AAPL.json"
    state, _ = watch.observe("AAPL", [base], base, {}, AT)
    record(path, state)
    with closing(FilingIndex(db, model="stub", dimension=16)) as idx:
        idx.index_version("aapl", parts[0].document_id, 1, embed=Stub().embed)
        yield idx, base, path, state, parts


def test_new_fiscal_year_same_text_reused(ready):
    idx, base, path, state, parts = ready
    new = dict(event(base, "10-K", day=190), period="2026-06-30")
    state, _ = watch.observe("AAPL", [base, new], base, state, AT)
    record(path, state)
    assert not idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])
    process(idx, "AAPL", path, lambda _: html(), lambda _: pytest.fail("unnecessary embedding"))
    hits = idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])
    assert hits and all(p.document_id != parts[0].document_id and p.document_version == 1 for p in hits)
    assert idx.search([1.0] * 16, company_id="aapl", event_at=base["accepted"])[0].url == base["url"]


def test_partial_amendment_blocks_stale_result(ready):
    idx, base, path, state, _ = ready
    new = event(base)
    state, _ = watch.observe("AAPL", [base, new], base, state, AT)
    record(path, state)
    with pytest.raises(Problem, match="review_partial"):
        process(idx, "AAPL", path, lambda _: b"<html>Part III only</html>", Stub().embed_batch)
    assert not idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])
    assert idx.search([1.0] * 16, company_id="aapl", event_at=base["accepted"])
    assert json.loads(path.read_text())["entries"][new["number"]]["state"] == "pending"


def test_resume_new_content_only(ready):
    idx, base, path, state, parts = ready
    new = event(base)
    state, _ = watch.observe("AAPL", [base, new], base, state, AT)
    record(path, state)
    raw = html().replace(b">10-K<", b">10-K/A<").replace(b"Product ", b"Revised service ")
    calls = []

    def embed(texts):
        if calls:
            raise RngdError("quota_exhausted")
        calls.extend(texts)
        return Stub().embed_batch(texts)

    with pytest.raises(RngdError):
        process(idx, "AAPL", path, lambda _: raw, embed)
    assert len(calls) == 16
    assert not idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])

    def resume(texts):
        assert set(calls).isdisjoint(texts)
        calls.extend(texts)
        return Stub().embed_batch(texts)

    def fail(_):
        pytest.fail("unexpected request")

    process(idx, "AAPL", path, fail, resume)
    process(idx, "AAPL", path, fail, fail)
    assert len(calls) == 32 and all("Revised service" in t for t in calls)
    assert load_version(idx.db, 1, company_id="aapl", document_id=parts[0].document_id) == parts
    assert {
        p.document_version for p in idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])
    } == {2}
    with idx.db.transaction() as c:
        assert c.execute("SELECT count(*) FROM company_documents").fetchone()[0] == 2


def test_partial_does_not_block_later_year(ready):
    idx, base, path, state, _ = ready
    change = event(base)
    new = dict(event(base, "10-K", day=190, n=100), period="2026-06-30")
    state, _ = watch.observe("AAPL", [base, change, new], base, state, AT)
    record(path, state)
    raw = {change["url"]: b"Part III", new["url"]: html()}
    with pytest.raises(Problem, match="review_partial"):
        process(idx, "AAPL", path, raw.pop, lambda _: pytest.fail("unexpected embedding"))
    assert not raw
    assert not idx.search([1.0] * 16, company_id="aapl", event_at=change["accepted"])
    hits = idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])
    assert hits and all(p.url == new["url"] for p in hits)
    assert (
        json.loads(path.read_text())["entries"][change["number"]]["reason"] == "review_partial_amendment"
    )


def test_scan_apply_and_reopen(tmp_path, monkeypatch):
    from app import annual_sync as sync

    monkeypatch.setattr(sync, "MODEL", "stub")
    monkeypatch.setattr(sync, "DIM", 16)
    monkeypatch.setattr(sync.time, "sleep", lambda _: None)
    db = Database(tmp_path / "trial.sqlite3")
    parts, base, _ = sample(tmp_path, db)
    with closing(FilingIndex(db, model="stub", dimension=16)) as idx:
        idx.index_version("aapl", parts[0].document_id, 1, embed=Stub().embed)
    folder = tmp_path / "trial.sqlite3.filings" / "tracking"
    manifest = {"companies": {"AAPL": dict(base, status="saved")}}
    new = event(source())
    table = listing()
    recent = table["filings"]["recent"]
    for k, field in zip(
        ("form", "accessionNumber", "acceptanceDateTime", "reportDate", "primaryDocument"),
        ("form", "number", "accepted", "period", "name"),
        strict=True,
    ):
        recent[k].append(new[field])
    raw = html().replace(b">10-K<", b">10-K/A<").replace(b"Product 7 ", b"Changed product 7 ")
    fetched = []

    def respond(req):
        if req.url.host == "data.sec.gov":
            return httpx.Response(200, json=table)
        fetched.append(str(req.url))
        return httpx.Response(200, content=raw)

    model = Stub()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        for n in (1, 0):
            report = watch.scan(folder, manifest, client, at=AT, keys=["AAPL"], pause=lambda _: None)
            assert len(report["results"]["AAPL"]["pending"]) == n
            sync.apply_scan(tmp_path, folder, report, client, model=model)
            assert report["attempts"] == n and report["results"]["AAPL"]["pending"] == []
    assert fetched == [new["url"]] and model.n == 1
    with closing(FilingIndex(db, model="stub", dimension=16)) as idx:
        hits = idx.search([1.0] * 16, company_id="aapl", event_at=new["accepted"])
        assert hits and all(p.url == new["url"] for p in hits)


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_scan_stops_at_once_without_a_connection(tmp_path, error):
    base = dict(watch.annual_rows("AAPL", listing(), AT)[-1], status="saved")
    asked = []

    def respond(request):
        asked.append(request.url)
        raise error("away", request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        report = watch.scan(
            tmp_path,
            {"companies": {"AAPL": base, "AMD": base}},
            client,
            at=AT,
            keys=["AAPL", "AMD"],
            pause=lambda _: None,
        )
    assert report["results"] == {"AAPL": {"status": error.__name__}} and len(asked) == 1
    assert not list(tmp_path.iterdir())
