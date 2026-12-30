"""Real SQLite + FastAPI with synthetic, offline publisher traffic."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app import rss_translation
from app.db import Database, stamp
from app.main import create_app
from app.rss_rights import Rights
from app.rss_service import Service, attach

START = datetime(2026, 12, 28, 14, 30, tzinfo=UTC)
M = timedelta(minutes=1)
NEWS = frozenset({"cdw"})
BOTH = NEWS | {"fed_bcreg"}


def item(key=1, title="Market news", pub=START, slug=None):
    return f"""<item><guid>{key}</guid><title>{title}</title>
    <link>https://capitaldatawire.com/stories/article{slug or key}</link>
    <description>secret body</description><pubDate>{format_datetime(pub)}</pubDate></item>"""


def reply(*rows, etag='"tag"'):
    return httpx.Response(
        200,
        headers={"ETag": etag},
        content=("<rss><channel>" + "".join(rows) + "</channel></rss>").encode(),
    )


class Rig:
    def __init__(self, path, *replies):
        self.now = START
        self.path = path
        self.calls = []
        self.replies = iter(replies)
        self.server = self.restart()

    def restart(self, enabled=NEWS):
        return Service(
            self.path,
            enabled=enabled,
            clock=lambda: self.now,
            transport=httpx.MockTransport(self.respond),
        )

    def respond(self, request):
        self.calls.append(request.headers.get("if-none-match"))
        return next(self.replies)

    def run(self, minutes):
        self.now = START + minutes * M
        return asyncio.run(self.server.cycle("cdw"))


def test_repeat_revision_alternate_id_and_retention(tmp_path):
    r = Rig(
        tmp_path,
        *(reply(item()) for _ in range(3)),
        reply(item(2, "Correction", START + M, 1)),
        reply(item(2, "Final", START + M, 3), item(4, "Final")),
        reply(item(1, "Last", START + M, 5)),
        reply(),
    )
    for i in (0, 5, 10):
        assert r.run(i) == "received"
        r.server = r.restart()
        assert r.server.read()["total"] == 1
        assert r.server.read()["items"][0]["revision"] == 1
    r.run(15)
    assert r.server.read()["total"] == 1
    r.run(20)
    assert r.server.read()["total"] == 2
    r.run(25)
    latest = next(x for x in r.server.read()["items"] if x["title"] == "Last")
    assert latest["published_at"] == latest["received_at"] == stamp(START)
    assert latest["saved_at"] == stamp(START + 25 * M)
    assert latest["revision"] == 4
    assert b"secret body" not in r.server.cache.path.read_bytes()
    r.run(7 * 1440)
    with r.server.cache.transaction() as c:
        for table in ("items", "aliases", "translations"):
            assert not c.execute(f"SELECT * FROM {table}").fetchall()


def test_atomic_crash_restart_and_not_modified(tmp_path):
    r = Rig(
        tmp_path,
        reply(item()),
        reply(item(2), item(3), etag='"next"'),
        reply(item(2), item(3), etag='"next"'),
        httpx.Response(304),
    )
    r.run(0)
    with r.server.cache.transaction() as c:
        c.execute("""CREATE TRIGGER crash AFTER INSERT ON items WHEN NEW.id=3
                     BEGIN SELECT RAISE(ABORT,'injected error'); END""")
    assert r.run(5) == "cache_error"
    assert r.server.read()["total"] == 1
    assert r.server.read()["sources"][0]["status"] == "failed"
    r.server = r.restart()
    assert r.run(6) == "waiting"
    with r.server.cache.transaction() as c:
        c.execute("DROP TRIGGER crash")
    assert r.run(10) == "received"
    assert r.run(15) == "unchanged"
    assert r.calls == [None, '"tag"', '"tag"', '"next"']
    assert r.server.read()["total"] == 3


def test_status_retry_and_expiry(tmp_path):
    r = Rig(
        tmp_path,
        reply(*(item(i, pub=START - i * M) for i in range(6))),
        httpx.Response(429, headers={"Retry-After": "900"}),
        reply(item(6, pub=START + 18 * M)),
        httpx.Response(403),
    )
    assert r.server.read()["sources"][0]["status"] == "checking"
    r.run(0)
    data = r.server.read()
    assert (data["total"], len(data["items"])) == (6, 5)
    assert data["items"][0]["published_at"] == stamp(START)
    assert r.run(5) == "retry"
    r.server = r.restart()
    assert r.run(19) == "waiting"
    data = r.server.read()
    assert data["total"] == 6
    assert data["sources"][0]["success_at"] == stamp(START)
    assert data["sources"][0]["checked_at"] == stamp(START + 5 * M)
    assert r.run(20) == "received"
    assert r.server.read()["items"][0]["fresh"]
    r.run(25)
    r.server = r.restart()
    assert r.run(1440) == "waiting"
    assert r.server.read()["total"] == 1
    assert r.run(1458) == "waiting"
    assert r.server.read()["total"] == 0
    assert len(r.calls) == 4
    r.server = r.restart(frozenset())
    assert r.run(2000) == "disabled" and not r.server.read()["items"]


def test_one_publisher_can_stall_without_blocking_another(tmp_path):
    async def run():
        wait = asyncio.Event()
        started = asyncio.Event()

        async def slow(request):
            if "capitaldatawire" in request.url.host:
                started.set()
                await wait.wait()
                return httpx.Response(503)
            return reply()

        service = Service(
            tmp_path, enabled=BOTH, clock=lambda: START, transport=httpx.MockTransport(slow)
        )
        pending = asyncio.create_task(service.cycle("cdw"))
        await asyncio.wait_for(started.wait(), 3)
        other = Service(tmp_path, enabled=BOTH, clock=lambda: START, transport=httpx.MockTransport(slow))
        assert await other.cycle("cdw") == "busy"
        assert await service.cycle("fed_bcreg") == "received"
        wait.set()
        assert await pending == "retry"
        assert [s["status"] for s in service.read()["sources"]] == ["failed", "ok"]

    asyncio.run(run())


def test_service_lifespan_two_tabs_and_official_isolation(tmp_path):
    db = Database(tmp_path / "base.sqlite3")
    before = db.load_lists()
    r = Rig(tmp_path, reply(item()))
    with TestClient(attach(create_app(db), r.server)) as client:
        for _ in range(100):
            a = client.get("/rss")
            if a.json()["total"]:
                break
            time.sleep(0.02)
        assert a.json()["total"] == 1
        assert a.headers["cache-control"] == "no-store"
        assert client.get("/rss").json() == a.json()
        assert client.get("/events").status_code == 200
        assert client.get("/companies").status_code == 200
        assert client.post("/ask", json={}).status_code == 422
        assert len(r.calls) == 1
        after = db.load_lists()
        assert after.pop("checked_at") >= before.pop("checked_at")
        assert after == before
    with TestClient(attach(create_app(db), r.restart())) as client:
        assert client.get("/rss").json() == a.json()
    assert len(r.calls) == 1
    assert b"Market news" not in db.path.read_bytes()


def test_no_injected_links_or_unknown_sources(tmp_path):
    r = Rig(tmp_path, reply(item()))
    r.run(0)
    with r.server.cache.transaction() as c:
        c.execute("UPDATE items SET url='javascript:evil()'")
    assert not r.server.read()["items"]
    assert not r.restart(frozenset({"watch", "curated", "mirror"})).enabled


TITLE = "Example Corp raises quarterly dividend to $0.25"
KO = "Example Corp 분기 배당금 $0.25로 인상"


@pytest.mark.parametrize("bad", ["$0.52", "-$0.25", "$25", "0.25%", "$0.25 million"])
def test_translation_numbers(bad):
    validate = rss_translation.validated
    assert not validate(TITLE, KO.replace("$0.25", bad))
    assert not validate(TITLE, KO.replace("Corp", "Inc"))
    assert not validate(TITLE, KO.replace("인상", "인하"))
    assert not validate(TITLE, KO.replace("분기", "연간"))
    assert validate(TITLE, KO) == KO


def permit_fake(monkeypatch):
    monkeypatch.setattr(rss_translation, "rights", lambda *a, **kw: Rights(True, True, True, True))


def test_translation_requires_consent_permission_and_fresh_publication(tmp_path, monkeypatch):
    r = Rig(tmp_path, reply(item(title=TITLE)), reply(item(2, TITLE, START + M)))
    calls = []

    async def model(title):
        calls.append(title)
        return KO

    def once(approved):
        translator = rss_translation.Translator(model, lambda: True, approved)
        return asyncio.run(translator.run_one(r.server.cache, NEWS, r.server.clock))

    r.run(0)
    with monkeypatch.context() as m:
        permit_fake(m)
        assert once(True) == "skipped"
    r.run(5)
    assert once(True) == "skipped"
    permit_fake(monkeypatch)
    assert once(False) == "skipped"
    assert calls == []
    with r.server.cache.transaction() as c:
        assert c.execute("SELECT count(*) FROM translations").fetchone()[0] == 0


def test_concurrent_translation_cache_budget_and_revocation(tmp_path, monkeypatch):
    r = Rig(tmp_path, reply(), reply(item(2, TITLE, START + M), item(3, TITLE, START + M)))
    r.run(0)
    r.run(5)
    calls = []

    async def model(title):
        calls.append(title)
        await asyncio.sleep(0.01)
        return KO

    async def work():
        denied = rss_translation.Translator(model, lambda: False, True)
        assert await denied.run_one(r.server.cache, NEWS, r.server.clock) == "budget"
        assert not calls
        r.server.translator = t = rss_translation.Translator(model, lambda: True, True)

        async def once():
            return await t.run_one(r.restart().cache, NEWS, r.server.clock)

        assert sorted(await asyncio.gather(once(), once())) == ["skipped", "translated"]
        assert await once() == "skipped"

    with monkeypatch.context() as m:
        permit_fake(m)
        asyncio.run(work())
        assert calls == [TITLE]
        assert [x["translation"] for x in r.server.read()["items"]] == [KO, KO]
    assert [x["translation"] for x in r.server.read()["items"]] == [None, None]


@pytest.mark.parametrize("case", ["unavailable", "invalid", "superseded", "timeout"])
def test_translator_fallback(tmp_path, monkeypatch, case):
    permit_fake(monkeypatch)
    r = Rig(tmp_path, reply(), reply(item(2, TITLE, START + M)), reply(item(2, "Corrected", START + M)))
    r.run(0)
    r.run(5)

    async def model(title):
        if case == "unavailable":
            raise ConnectionError
        if case == "timeout":
            await asyncio.sleep(0.6)
        if case == "superseded":
            r.now = START + 10 * M
            await r.server.cycle("cdw")
            return KO
        return "Bad translation"

    t = rss_translation.Translator(model, lambda: True, True, 0.3)
    r.server.translator = t
    assert asyncio.run(t.run_one(r.server.cache, NEWS, r.server.clock)) == (
        "unavailable" if case == "timeout" else case
    )
    record = r.server.read()["items"][0]
    assert record["title"] == ("Corrected" if case == "superseded" else TITLE)
    assert record["translation"] is None
    assert asyncio.run(t.run_one(r.server.cache, NEWS, r.server.clock)) == "skipped"


def test_launcher_flag_and_cache_failure_do_not_disable_official_app(tmp_path, monkeypatch):
    from app import launch, rss_service

    site = tmp_path / "dist"
    site.mkdir()
    (site / "index.html").write_text("home")
    monkeypatch.setattr(launch, "SITE", site)
    db = Database(tmp_path / "isolated.sqlite3")
    monkeypatch.setattr(launch, "create_rngd_app", lambda: create_app(db))
    monkeypatch.setattr(rss_service, "ROOT", tmp_path)
    calls = []

    async def fake_cycle(self, key):
        calls.append(key)

    monkeypatch.setattr(Service, "cycle", fake_cycle)

    def check(expected):
        with TestClient(launch.service_app(), base_url="http://127.0.0.1:8321") as client:
            assert client.get("/rss").status_code == expected
            assert client.get("/events").status_code == 200
            assert client.get("/").text == "home"

    monkeypatch.delenv("VITE_NCR_RSS", raising=False)
    check(404)
    assert not calls
    monkeypatch.setenv("VITE_NCR_RSS", "1")
    check(200)
    assert sorted(calls) == ["cdw", "claims_journal", "fed_bcreg", "insurance_journal"]

    def deny(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(rss_service, "Service", deny)
    check(503)


def test_cache_rebuild_after_official_backup(tmp_path):
    from app.snapshots import copy_verified

    db = Database(tmp_path / "official.sqlite3")
    r = Rig(tmp_path / "cache", reply(item()))
    assert r.run(0) == "received"
    saved = tmp_path / "backup.sqlite3"
    restored = tmp_path / "restored.sqlite3"
    copy_verified(db.path, saved)
    copy_verified(saved, restored)
    assert b"Market news" not in restored.read_bytes()
    with db.transaction() as before, Database(restored).transaction() as after:
        assert list(before.iterdump()) == list(after.iterdump())
    new = Rig(tmp_path / "restored-cache", reply(item()))
    assert new.server.read()["total"] == 0
    assert new.run(0) == "received"
    assert new.server.read()["items"] == r.server.read()["items"]
