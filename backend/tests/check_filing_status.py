"""Opt-in offline acceptance test. Set NCR_FILING_SNAPSHOT to a trusted 6.5-C snapshot-1000."""

import json
import os
import shutil
import time
from contextlib import closing, nullcontext
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_news_loop import NoFeeds, wall_clock

from app import annual_setup, annual_sync, launch, news_loop, sec_annual, sec_watch, service_status
from app import service_snapshot as ss
from app.company_knowledge import load_version
from app.db import Database, stamp, time_of
from app.filing_index import FilingIndex
from app.rngd import RngdSettings


def test_saved_filings_recovery(tmp_path, monkeypatch):
    original = Path(os.environ["NCR_FILING_SNAPSHOT"]).resolve(strict=True)

    def files():
        return {f.relative_to(original): ss.digest(f) for f in original.rglob("*") if f.is_file()}

    before = files()
    manifest = json.loads((original / "snapshot.json").read_bytes())
    assert manifest["checked"]["paragraphs"] == 2450
    assert all(before[Path(k)] == v for k, v in manifest["files"].items())
    home = tmp_path / "data"
    shutil.copytree(original, home, ignore=shutil.ignore_patterns("snapshot.json"))
    db = Database(home / ss.DB)
    for module in (annual_setup, annual_sync, launch, news_loop, service_status):
        monkeypatch.setattr(module, "LIVE", db.path)
    monkeypatch.setattr(launch, "HOME", home)
    monkeypatch.setattr(service_status, "server_part", lambda _: ("정상", "offline test"))
    clock = wall_clock(monkeypatch, time_of(manifest["utc"]) + timedelta(days=1))
    with closing(FilingIndex(db, model=annual_setup.MODEL, dimension=annual_setup.DIM)) as index:
        with db.transaction() as conn:
            doc = conn.execute(
                "SELECT doc_id FROM company_documents WHERE company_id='nvda'"
            ).fetchone()[0]
        parts = load_version(db, 1, company_id="nvda", document_id=doc)
        primary = index._receipt(parts[0])
        spare = index._spare(primary)
        assert primary.exists()
    assert len(launch.ready_companies(db)) == 10
    saved = spare.read_bytes()
    primary.unlink()
    spare.unlink()
    initial = len(launch.ready_companies(db))
    assert initial == 9
    worker = SimpleNamespace(began=stamp(), started=time.monotonic(), alive=lambda: True, log="", why="")
    output = home / "worker.json"
    seen = []
    urls = []

    def respond(request):
        url = str(request.url)
        urls.append(url)
        if len(seen) in (0, 1, 4):
            return httpx.Response(503)
        key = next(
            k
            for k, num in sec_annual.COMPANIES.items()
            if url == f"https://data.sec.gov/submissions/CIK{num:010d}.json"
        )
        tracking = original / ss.FILES / "tracking" / (key + ".json")
        entries = json.loads(tracking.read_bytes())["entries"].values()
        fields = {
            "form": "form",
            "accessionNumber": "number",
            "acceptanceDateTime": "accepted",
            "reportDate": "period",
            "primaryDocument": "name",
        }
        recent = {field: [e[column] for e in entries] for field, column in fields.items()}
        return httpx.Response(
            200, json={"cik": sec_annual.COMPANIES[key], "tickers": [key], "filings": {"recent": recent}}
        )

    client = httpx.Client

    def offline(**kwargs):
        return client(**(kwargs | {"transport": httpx.MockTransport(respond)}))

    monkeypatch.setattr(httpx, "Client", offline)
    monkeypatch.setattr(news_loop, "scan", lambda *args: sec_watch.scan(*args, pause=lambda _: None))
    cfg = RngdSettings(
        "https://example.org/v1",
        "fixture",
        annual_setup.GENERATOR,
        annual_setup.MODEL,
        annual_setup.DIM,
        5,
        daily_limit=1,
        max_retries=0,
    )
    meter = news_loop.Meter(
        cfg, db, None, httpx.MockTransport(lambda _: pytest.fail("model request")), purpose="auto"
    )

    def observe():
        data = json.loads(output.read_bytes())
        state = service_status.look(db, worker, initial, "")["공시"]
        seen.append(state)
        print(len(seen), state[0], flush=True)
        service_status.show({"공시": state})
        assert data["filing_checks"]["index"]["ready"] == [9, 10, 9, 10, 10, 10][len(seen) - 1]

    def advance(_):
        observe()
        if len(seen) in (1, 3):
            spare.write_bytes(saved)
        if len(seen) == 2:
            primary.unlink()
            spare.unlink()
        clock["wall"] += timedelta(hours=6)

    with news_loop.exclusive(db.path):
        report = news_loop.run(
            db,
            meter,
            tuple(k.lower() for k in sec_annual.COMPANIES),
            rounds=6,
            jobs=1,
            interval=60,
            output=output,
            contact="test@example.org",
            sleep=advance,
            feeds_factory=lambda *args, **kw: nullcontext(NoFeeds()),
        )
        observe()
    assert [s[0] for s in seen] == ["부분", "확인 못 함", "부분", "정상", "확인 못 함", "정상"]
    assert all("9/10" in seen[i][1] for i in (0, 2))
    assert "실패" in seen[0][1] and "모두 확인" in seen[2][1]
    assert all("10/10" in seen[i][1] for i in (1, 3, 4, 5))
    assert [i + 1 for i, (_, text) in enumerate(seen) if "정상" in text] == [4, 6]
    assert len(urls) == 33 and not meter.ids and not report["requests"]
    assert primary.exists() and len(launch.ready_companies(db)) == 10
    checked = ss.backup(home, tmp_path / "backup")
    assert all(checked[k] == v for k, v in manifest["checked"].items())
    assert files() == before
    print(
        "Archive files unchanged",
        len(before),
        "SEC mock requests",
        len(urls),
        "Model calls",
        len(meter.ids),
        checked,
    )
