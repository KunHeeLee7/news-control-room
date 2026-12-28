"""Offline regressions for annual acquisition, identity, storage and scoped vector lookup."""

import hashlib
import random
from contextlib import closing
from datetime import timedelta

import httpx
import pytest

from app import sec_annual as sec
from app.annual_parts import extract, register
from app.annual_setup import build, verify_one
from app.db import Database, time_of
from app.filing_index import FilingIndex, IndexUnavailable
from app.rngd import RngdError

AT = time_of("2026-12-27T03:00:00Z")
CONTACT = "test@example.org"


def listing(key="AAPL"):
    return {
        "cik": sec.COMPANIES[key],
        "tickers": [key],
        "filings": {
            "recent": {
                "form": ["10-Q", "10-K", "10-K", "10-K"],
                "reportDate": ["2026-06-30", "2024-12-31", "2025-12-31", "2026-12-31"],
                "primaryDocument": ["q.htm", "old.htm", "new.htm", "future.htm"],
                "acceptanceDateTime": [
                    "2026-07-20T18:00:00Z",
                    "2025-01-20T18:00:00Z",
                    "2026-01-20T18:00:00Z",
                    "2027-01-20T18:00:00Z",
                ],
                "accessionNumber": [f"0000000001-26-00000{i}" for i in range(1, 5)],
            }
        },
    }


def html(key="AAPL"):
    return (
        f"""<html><ix:header>
    <ix:nonNumeric name="dei:EntityCentralIndexKey">{sec.COMPANIES[key]}</ix:nonNumeric>
    <ix:nonNumeric name="dei:DocumentType">10-K</ix:nonNumeric></ix:header>
    <ix:nonNumeric name="dei:TradingSymbol">{key}</ix:nonNumeric>
    <table><tr><td>Item 1.</td><td>Business</td><td>Item 1A. Risk Factors</td>
    <td>Item 1B. Unresolved Staff Comments</td></tr></table>
    <div>Item 1.</div><p>Business</p>
    <div style="display: none"><div>DO NOT INDEX</div></div><script>DO NOT INDEX</script>"""
        + "".join(
            f"<p>Product {i} provides a service to customers in many geographic regions.</p>"
            for i in range(32)
        )
        + "<div>ITEM 1A.RISK FACTORS</div>"
        + "".join(
            f"<p>Risk {i} of rapid inflation in the supply chain puts pressure on operations.</p>"
            for i in range(32)
        )
        + "<p>Item 1B. Unresolved Staff Comments</p><p>DO NOT INDEX</p></html>"
    ).encode()


def capture(tmp_path, handler):
    return sec.capture(
        tmp_path, CONTACT, transport=httpx.MockTransport(handler), pause=lambda _: None, accept=extract
    )


def test_history_and_amendment_scope():
    doc = listing("AMD")
    r = doc["filings"]["recent"]
    assert [i["name"] for i in sec.candidates("AMD", doc, AT)] == ["new.htm", "old.htm"]
    r["form"][0] = "10-K/A"
    r["reportDate"][0] = r["reportDate"][2]
    assert sec.candidates("AMD", doc, AT)[0]["amendment"]
    r["accessionNumber"][0] = "0000002488-26-000021"
    assert sec.candidates("AMD", doc, AT)[0]["amendment"]
    r["accessionNumber"][2] = "0000002488-26-000018"
    assert not sec.candidates("AMD", doc, AT)[0]["amendment"]
    with pytest.raises(sec.Problem, match="wrong_company"):
        sec.candidates("MSFT", doc, AT)
    r["form"].pop()
    with pytest.raises(ValueError):
        sec.candidates("AMD", doc, AT)


@pytest.mark.parametrize("name", ["../unsafe.htm", "https://other.test/x.htm", "x.htm?query", "x.pdf"])
def test_paths(name):
    with pytest.raises(sec.Problem, match="invalid_path"):
        sec.url_for("AAPL", "0000000001-26-000001", name)


@pytest.mark.parametrize("code", [403, 429, 503])
def test_backoff_and_no_contact_in_file(tmp_path, code):
    def handler(req):
        assert req.url.host == "data.sec.gov" and CONTACT in req.headers["User-Agent"]
        return httpx.Response(code)

    result = capture(tmp_path, handler)
    assert result["requests"] == 1 and result["companies"]["MSFT"]["status"] == "not_requested"
    assert CONTACT not in (tmp_path / "manifest.json").read_text()


def test_collect_and_repeat(tmp_path):
    def handler(req):
        if req.url.host == "data.sec.gov":
            k = next(k for k, v in sec.COMPANIES.items() if f"{v:010d}" in req.url.path)
            return httpx.Response(200, json=listing(k))
        assert req.url.host == "www.sec.gov"
        k = next(k for k, v in sec.COMPANIES.items() if f"/data/{v}/" in req.url.path)
        if k == "AAPL" and req.url.path.endswith("/new.htm"):
            return httpx.Response(200, content=b"<html>not a filing</html>")
        if k == "AMD":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, content=html(k))

    first = capture(tmp_path, handler)
    assert first["companies"]["AMD"]["status"] == "ReadTimeout"
    assert first["companies"]["AAPL"]["name"] == "old.htm"
    assert first["companies"]["NFLX"]["status"] == "saved"
    again = capture(tmp_path, handler)
    assert again["requests"] == 12
    assert sum(bool(v.get("reused")) for v in again["companies"].values()) == 9


def test_interrupted_download_continues(tmp_path):
    def handler(req):
        key = next(
            k
            for k, v in sec.COMPANIES.items()
            if f"{v:010d}" in req.url.path or f"/data/{v}/" in req.url.path
        )
        if req.url.host == "data.sec.gov":
            return httpx.Response(200, json=listing(key))
        return httpx.Response(200, content=html(key))

    waits = iter([None] * 6)

    def pause(_):
        # Three companies are complete when the fourth listing would be requested.
        if next(waits, "stop") == "stop":
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        sec.capture(
            tmp_path, CONTACT, transport=httpx.MockTransport(handler), pause=pause, accept=extract
        )
    assert (tmp_path / "progress.json").exists() and not (tmp_path / "manifest.json").exists()
    again = capture(tmp_path, handler)
    assert [bool(row["reused"]) for row in again["companies"].values()] == [True] * 3 + [False] * 7
    assert again["requests"] == 17 and {r["status"] for r in again["companies"].values()} == {"saved"}


def sample(folder, db):
    raw = html()
    entry = sec.candidates("AAPL", listing(), AT)[0]
    entry["sha256"] = hashlib.sha256(raw).hexdigest()
    path = folder / (entry["sha256"] + ".htm")
    path.write_bytes(raw)
    return register(db, folder, "AAPL", entry), entry, path


def test_integrity_and_atomicity(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    parts, entry, path = sample(tmp_path, db)
    assert len(parts) == 64 and all("DO NOT INDEX" not in p.text for p in parts)
    assert register(db, tmp_path, "AAPL", entry) == parts
    with pytest.raises(sec.Problem, match="filing_identity"):
        extract(html("AMD"), entry)
    with pytest.raises(sec.Problem, match="section_boundaries"):
        extract(html().replace(b"ITEM 1A.", b"ITEM 3."), entry)
    with pytest.raises(sec.Problem, match="metadata_mismatch"):
        register(db, tmp_path, "AAPL", dict(entry, amendments=["unknown"]))
    with pytest.raises(sec.Problem, match="conflicting_version"):
        register(db, tmp_path, "AAPL", dict(entry, accepted="2025-03-01T22:00:00Z"))
    path.write_bytes(b"damage")
    with pytest.raises(sec.Problem, match="bad_digest"):
        register(db, tmp_path, "AAPL", entry)
    with db.transaction() as c:
        assert c.execute("select count(*) from company_documents").fetchone()[0] == 1
        assert not c.execute("pragma foreign_key_check").fetchall()


class Stub:
    def __init__(self, fail=False):
        self.fail = fail
        self.n = 0

    def embed(self, text):
        return random.Random(text).sample(range(-500, 500), 16)

    def embed_batch(self, texts):
        self.n += 1
        if self.n == 2 and self.fail:
            raise RngdError("quota_exhausted")
        return list(map(self.embed, texts))


def test_partial_resume_and_no_future(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    parts, _, _ = sample(tmp_path, db)
    report = {"companies": {"AAPL": {}}, "calls": []}
    out = tmp_path / "out.json"
    with closing(FilingIndex(db, model="stub", dimension=16)) as index:
        with pytest.raises(RngdError, match="quota_exhausted"):
            build(index, {"AAPL": parts}, report, out, lambda: Stub(True))
        assert index.collection.count() == 16
        with pytest.raises(IndexUnavailable):
            index.search([1.0] * 16, company_id="aapl", event_at=parts[0].published_at)
    with closing(FilingIndex(db, model="stub", dimension=16)) as index:
        report["calls"] = []
        build(index, {"AAPL": parts}, report, out, Stub)
        assert report["companies"]["AAPL"]["added"] == 48
        assert len(report["calls"]) == 4
        verify_one(index, parts, report["companies"]["AAPL"])
        assert not index.search([1.0] * 16, company_id="msft", event_at=parts[0].published_at)
        index.collection.delete(ids=[index.collection.get(limit=1)["ids"][0]])
        with pytest.raises(sec.Problem, match="incomplete"):
            verify_one(index, parts, {})
        report["calls"] = []
        build(index, {"AAPL": parts}, report, out, Stub)
        assert report["companies"]["AAPL"]["added"] == 1
    with pytest.raises(ValueError):
        FilingIndex(db, model="stub", dimension=17)


def service_capture(folder, handler, anchors):
    return sec.capture(
        folder,
        CONTACT,
        transport=httpx.MockTransport(handler),
        pause=lambda _: None,
        accept=extract,
        anchors=anchors,
    )


def stored_downloads(folder):
    rows = {}
    for key in sec.COMPANIES:
        raw = html(key)
        digest = hashlib.sha256(raw).hexdigest()
        (folder / (digest + ".htm")).write_bytes(raw)
        rows[key] = dict(
            sec.candidates(key, listing(key), AT)[0], status="saved", sha256=digest, skipped=[]
        )
    for name in ("manifest.json", "progress.json"):
        sec.record(folder / name, {"companies": rows})
    return rows


@pytest.mark.parametrize("bad", [None, b"{", b'{"companies":[]}', b'{"companies":{"NVDA":null}}'])
def test_catalog_from_checked_progress_without_network(tmp_path, bad):
    stored_downloads(tmp_path)
    path = tmp_path / "manifest.json"
    if bad is None:
        path.unlink()
    else:
        path.write_bytes(bad)
    assert sec.source_issues(tmp_path)
    report = service_capture(tmp_path, lambda _: pytest.fail("network request"), {})
    assert report["requests"] == 0
    assert not sec.source_issues(tmp_path)


@pytest.mark.parametrize("bad", [None, b"damaged"])
def test_raw_only_retries_and_preserves_healthy_companies(tmp_path, bad, monkeypatch):
    from test_news_loop import wall_clock

    clock = wall_clock(monkeypatch, AT)
    rows = stored_downloads(tmp_path)
    old = rows["NVDA"]
    path = tmp_path / (old["sha256"] + ".htm")
    if bad is None:
        path.unlink()
    else:
        path.write_bytes(bad)
    requests = []
    replies = iter(
        [
            httpx.Response(429),
            httpx.Response(200, content=html("NVDA") + b" "),
            httpx.Response(200, content=html("NVDA")),
        ]
    )

    def reply(req):
        requests.append(str(req.url))
        return next(replies)

    for status in ("http_429", "changed_original", "saved"):
        report = service_capture(tmp_path, reply, {})
        assert report["requests"] == 1
        assert report["companies"]["NVDA"]["status"] == status
        assert report["companies"]["NVDA"]["sha256"] == old["sha256"]
        assert all(r["status"] == "saved" for k, r in report["companies"].items() if k != "NVDA")
        if status != "saved":
            assert set(sec.source_issues(tmp_path)) == {"NVDA"}
            assert (path.read_bytes() if path.exists() else None) == bad
        if status == "http_429":
            before = (tmp_path / "manifest.json").read_bytes()
            clock["wall"] += timedelta(minutes=14)
            blocked = service_capture(tmp_path, reply, {})
            assert blocked["requests"] == 0 and requests == [old["url"]]
            assert blocked["companies"]["NVDA"]["status"] == "http_429"
            assert (tmp_path / "manifest.json").read_bytes() == before
            clock["wall"] += timedelta(minutes=1)
    assert requests == [old["url"]] * 3
    assert not sec.source_issues(tmp_path)
    assert service_capture(tmp_path, reply, {})["requests"] == 0


def test_lost_catalog_pins_existing_accession_even_after_newer_annual(tmp_path):
    rows = stored_downloads(tmp_path)
    del rows["NVDA"]
    for name in ("manifest.json", "progress.json"):
        sec.record(tmp_path / name, {"companies": rows})
    earlier = sec.candidates("NVDA", listing("NVDA"), AT)[1]
    urls = []

    def reply(req):
        urls.append(str(req.url))
        if req.url.host == "data.sec.gov":
            return httpx.Response(200, json=listing("NVDA"))
        return httpx.Response(200, content=html("NVDA"))

    result = service_capture(tmp_path, reply, {"NVDA": (earlier["url"], earlier["accepted"])})
    assert result["companies"]["NVDA"]["number"] == earlier["number"]
    assert len(urls) == 2 and urls[-1] == earlier["url"]
    missing = service_capture(tmp_path, reply, {"NVDA": ("wrong", earlier["accepted"])})
    assert missing["companies"]["NVDA"]["status"] == "baseline_unavailable"
    assert missing["requests"] == 1


def test_no_contact_to_unvalidated_manifest_url(tmp_path):
    rows = stored_downloads(tmp_path)
    rows["AAPL"]["url"] = "https://example.org/fake.htm"
    for name in ("manifest.json", "progress.json"):
        sec.record(tmp_path / name, {"companies": rows})
    assert sec.source_issues(tmp_path) == {"AAPL": "manifest_missing_or_invalid"}

    def reply(req):
        assert req.url.host == "data.sec.gov"
        return httpx.Response(403)

    assert service_capture(tmp_path, reply, {})["requests"] == 1


def test_service_repairs_missing_paragraph_without_model(tmp_path, monkeypatch):
    from app import annual_setup as setup

    db = Database(tmp_path / "news.sqlite3")
    folder = tmp_path / "annual/sec"
    folder.mkdir(parents=True)
    monkeypatch.setattr(setup, "LIVE", db.path)
    monkeypatch.setattr(setup, "DIM", 16)
    monkeypatch.setattr(setup, "MODEL", "stub")
    monkeypatch.setattr(setup, "COMPANIES", {"AAPL": sec.COMPANIES["AAPL"]})
    monkeypatch.setattr(setup, "live_client", lambda **_: pytest.fail("unexpected model call"))
    parts, entry, _ = sample(folder, db)
    sec.record(folder / "manifest.json", {"companies": {"AAPL": dict(entry, status="saved")}})
    with closing(FilingIndex(db, model="stub", dimension=16)) as index:
        index.index_version("aapl", parts[0].document_id, 1, embed=Stub().embed)
    snap = next(tmp_path.glob("news.sqlite3.filings/*.json"))
    original = snap.read_bytes()
    snap.unlink()
    out = setup.setup("index", service=True)
    assert out["status"] == "ok" and not out["calls"] and snap.read_bytes() == original
    assert out["companies"]["AAPL"]["added"] == 0
