"""Hosted origin, worker, and browser protocol. No live DB, feed, key, or NPU."""

import time
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient
from test_rss_edition import NOW, TITLE, C, D, I, article, xml

from app import deploy_server as deploy
from app import rss_service
from app.db import Database
from app.main import create_app
from app.rss_sources import SOURCES

SITE = "https://news-control-room.vercel.app"
OTHER = "https://screen.example.org"
HOST = "studio.example.ts.net"
REQUEST = {
    "Origin": SITE,
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "cross-site",
    "Sec-Fetch-Dest": "empty",
    "Accept": "text/html",
}


@pytest.fixture
def app_factory(tmp_path, monkeypatch):
    db = Database(tmp_path / "official.sqlite3")
    monkeypatch.setattr(deploy, "create_rngd_app", lambda: create_app(db))
    monkeypatch.setattr(rss_service, "ROOT", tmp_path)
    monkeypatch.delenv("DEPLOY_RSS", raising=False)
    calls = []
    services = []
    feeds = {
        I: [article(I)],
        C: [article(C, title=TITLE.replace("15 million", "15M"))],
        D: [article(D, title='Water & rail "orders"')],
    }
    real = rss_service.Service

    def respond(request):
        key = next(k for k, s in SOURCES.items() if str(request.url) == s.feed_url)
        calls.append(key)
        if feeds[key] is None:
            return httpx.Response(503)
        return httpx.Response(200, content=xml(*feeds[key]))

    def build(folder, *, enabled):
        assert folder == tmp_path / "data" / "rss-web"
        assert enabled == {D, I, C}
        srv = real(folder, enabled=enabled, clock=lambda: NOW, transport=httpx.MockTransport(respond))
        services.append(srv)
        return srv

    monkeypatch.setattr(rss_service, "Service", build)

    def client(origins=(SITE, OTHER)):
        app = deploy.service_app([HOST], origins)
        return TestClient(app, base_url=f"https://{HOST}", client=("192.0.2.10", 4321))

    return client, services, calls, feeds


def after_first_cycle(client):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get("/rss/home", headers=REQUEST)
        assert response.status_code == 200
        states = ET.fromstring(response.text).findall("ul/li")
        if len(states) == 3 and all(s.get("data-status") in {"ok", "failed"} for s in states):
            return response
        time.sleep(0.02)
    pytest.fail("worker did not finish first cycle")


def test_web_worker_only_fetches_once_and_preserves_credit(app_factory):
    client, services, calls, _ = app_factory
    with client() as c:
        response = after_first_cycle(c)
        assert response.headers["access-control-allow-origin"] == SITE
        assert "no-store" in response.headers["cache-control"]
        assert response.headers["content-type"].startswith("text/html")
        assert "secret-test-body" not in response.text
        root = ET.fromstring(response.text)
        assert [root.get("data-" + k) for k in ("articles", "overlap", "candidates")] == ["3", "1", "2"]
        for link in root.findall("article/a"):
            key = link.get("data-key")
            assert link.findtext("b") == SOURCES[key].publisher
            assert link.get("href").startswith("https://" + SOURCES[key].article_host + "/")
            assert link.get("rel") == "noopener noreferrer"
        assert {link.findtext("span") for link in root.findall("article/a")} == {
            TITLE,
            TITLE.replace("15 million", "15M"),
            'Water & rail "orders"',
        }
        for _ in range(5):
            assert c.get("/rss/home", headers=REQUEST).text == response.text
        assert sorted(calls) == sorted([D, I, C])
        assert c.get("/rss").status_code == 404
        assert "/rss/home" not in c.get("/openapi.json").json()["paths"]
        official = c.get("/events").json()
        assert official["fresh"] == official["past"] == official["major"] == []
        assert c.get("/companies").status_code == 200
        assert c.get("/health").status_code == 200
        assert c.post("/ask", json={}).status_code == 422
        with services[0].cache.transaction(write=False) as conn:
            assert {row[0] for row in conn.execute("SELECT source FROM items")} == {D}
    assert not services[0]._pages


def test_only_expected_screen_gets_the_fragment(app_factory):
    client, *_ = app_factory
    c = client()
    for change in [
        {"Origin": OTHER},
        {"Origin": SITE + ".example.org"},
        {"Origin": "null"},
        {"Sec-Fetch-Mode": "navigate"},
        {"Sec-Fetch-Dest": "document"},
        {"Accept": "application/json"},
    ]:
        response = c.get("/rss/home", headers=REQUEST | change)
        assert response.status_code == 403 and not response.content
    assert (
        c.get("/rss/home", headers={k: v for k, v in REQUEST.items() if k != "Origin"}).status_code
        == 403
    )
    assert c.get("/rss/home", headers=[*REQUEST.items(), ("Origin", OTHER)]).status_code == 403
    assert c.get("/rss/home", headers=REQUEST | {"Host": "wrong.example.org"}).status_code == 400


def test_off_or_unlisted_does_not_start_rss(app_factory, monkeypatch):
    client, services, *_ = app_factory
    with client([OTHER]) as c:
        assert c.get("/rss/home", headers=REQUEST).status_code == 404
    monkeypatch.setenv("DEPLOY_RSS", "0")
    with client() as c:
        assert c.get("/rss/home", headers=REQUEST).status_code == 404
        assert c.get("/events").status_code == 200
    assert not services


def test_one_bad_feed_does_not_block_others(app_factory):
    client, _, _, feeds = app_factory
    feeds[I] = None
    with client() as c:
        root = ET.fromstring(after_first_cycle(c).text)
        assert root.find(f"ul/li[@data-key='{I}']").get("data-status") == "failed"
        assert {a.get("data-key") for a in root.findall("article/a")} == {D, C}
        assert c.get("/health").status_code == 200


def test_cache_init_failure_is_scoped_to_panel(app_factory, monkeypatch):
    client, *_ = app_factory

    def broken(*args, **kwargs):
        raise OSError("private path")

    monkeypatch.setattr(rss_service, "Service", broken)
    with client() as c:
        r = c.get("/rss/home", headers=REQUEST)
        assert r.status_code == 503 and not r.content
        assert c.get("/rss/home").status_code == 403
        assert c.get("/health").status_code == c.get("/events").status_code == 200
