"""8.3 local HTML, permissions, release times and service isolation. Synthetic feeds only."""

from xml.etree import ElementTree as ET

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_rss_edition import NOW, TITLE, C, D, F, I, M, Rig, article

from app import rss_service
from app.db import Database, stamp
from app.main import create_app
from app.rss_home import attach_home
from app.rss_sources import SOURCES, Use

HEADERS = {"Accept": "text/html", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"}


def client(service, host="127.0.0.1", ip="127.0.0.1", app=None):
    app = app or FastAPI()
    rss_service.attach(app, service)
    attach_home(app, service)
    return TestClient(app, base_url=f"http://{host}:8339", client=(ip, 4123), headers=HEADERS)


def home(c):
    response = c.get("/rss/home")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    assert "text/html" in response.headers["content-type"]
    assert "secret-test-body" not in response.text
    return ET.fromstring(response.text)


def test_original_links_in_one_group_and_no_leak_to_json_or_official_db(tmp_path):
    feeds = {
        D: [article(D, title='Demand & supply "survey"')],
        F: [article(F, title="Official bank supervision notice")],
        I: [article(I, at=NOW - M)],
        C: [article(C), article(C, 2, TITLE.replace("15", "16"))],
    }
    rig = Rig(tmp_path / "rss", feeds)
    db = Database(tmp_path / "official.sqlite3")
    for key in feeds:
        assert rig.run(key) == "received"
    with client(rig.server, app=create_app(db)) as c:
        # The official /events request advances its own last-check time. Compare only RSS reads.
        assert c.get("/events").status_code == 200
        before = db.load_lists(NOW)
        with db.transaction() as conn:
            original = list(conn.iterdump())
        root = home(c)
        assert [root.get("data-" + k) for k in ("articles", "overlap", "candidates")] == ["4", "1", "3"]
        assert len(root.findall("article")) == 3
        assert [a.get("data-key") for a in root.findall("article")[-1]] == [I, C]
        assert root.find("article/a/span").text == 'Demand & supply "survey"'
        links = root.findall("article/a")
        for a in links:
            key = a.get("data-key")
            assert key != F and a.findtext("b") == SOURCES[key].publisher
            assert a.get("target") == "_blank" and a.get("rel") == "noopener noreferrer"
            assert a.get("href").startswith(f"https://{SOURCES[key].article_host}/")
            assert a.get("data-author") == ("ai" if key == D else "unknown")
            assert bool(a.get("data-saved")) == (key == D)
        assert len({a.get("href") for a in links}) == 4
        assert len(root.findall("ul/li")) == 3
        wire = c.get("/rss")
        assert wire.json()["total"] == 1 and TITLE not in wire.text and "/news/east/" not in wire.text
        assert "/rss/home" not in c.get("/openapi.json").json()["paths"]
        with db.transaction() as conn:
            assert list(conn.iterdump()) == original
        assert before == db.load_lists(NOW)
    assert len(rig.calls) == 4
    for path in tmp_path.rglob("*"):
        if path.is_file():
            blob = path.read_bytes()
            assert TITLE.encode() not in blob and b"/news/east/" not in blob, path.name


@pytest.mark.parametrize(
    "host,ip,change",
    [
        ("external.test", "127.0.0.1", {}),
        ("localhost", "10.0.0.1", {}),
        ("localhost", "127.0.0.1", {"Sec-Fetch-Site": "cross-site"}),
        ("127.0.0.1", "127.0.0.1", {"Sec-Fetch-Site": "same-site"}),
        ("127.0.0.1", "127.0.0.1", {"Sec-Fetch-Dest": "document"}),
        ("127.0.0.1", "127.0.0.1", {"Accept": "application/json"}),
    ],
)
def test_no_general_access(tmp_path, host, ip, change):
    rig = Rig(tmp_path, {I: [article(I)]})
    rig.run(I)
    r = client(rig.server, host, ip).get("/rss/home", headers=change)
    assert r.status_code == 403 and not r.content


def test_empty_restart_unavailable_and_disabled_are_distinct(tmp_path, monkeypatch):
    rig = Rig(tmp_path, {I: [article(I)], C: 403, D: []})
    c = client(rig.server)
    assert {x.get("data-status") for x in home(c).findall("ul/li")} == {"checking"}
    for key in (I, C, D):
        rig.run(key)
    snapshot = home(c)
    assert len(snapshot.findall("article")) == 1
    assert snapshot.find(f"ul/li[@data-key='{C}']").get("data-status") == "failed"
    again = home(client(rig.open()))
    assert not again.findall("article")
    waiting = again.find(f"ul/li[@data-key='{I}']")
    assert waiting.get("data-status") == "waiting" and waiting.get("data-next-at") == stamp(NOW + 60 * M)
    with monkeypatch.context() as patch:
        patch.setattr(rig.server, "enabled", frozenset({D}))
        assert not home(c).findall("article") and len(home(c).findall("ul/li")) == 1
    with monkeypatch.context() as patch:
        allow = type(SOURCES[I]).allows
        patch.setattr(
            type(SOURCES[I]),
            "allows",
            lambda s, u: False if s == SOURCES[I] and u == Use.ATTRIBUTED_FEED else allow(s, u),
        )
        assert not home(c).findall("article")
    rig.now += 60 * M
    rig.feeds[I] = [article(I, title="Updated order", at=rig.now, update=rig.now)]
    rig.run(I)
    a = home(c).find("article/a")
    assert a.get("data-revision") == "2" and a.find("time").get("datetime") == stamp(NOW)
    rig.now = NOW + 1440 * M
    assert not home(c).findall("article")
    assert len(rig.calls) == 4


def test_is_opt_in_and_unavailable_is_not_empty(tmp_path, monkeypatch):
    rig = Rig(tmp_path, {})
    app = rss_service.attach(FastAPI(), rig.server)
    assert TestClient(app).get("/rss/home").status_code == 404

    def fail():
        raise OSError("not exposed")

    monkeypatch.setattr(rig.server, "home", fail)
    res = client(rig.server).get("/rss/home")
    assert res.status_code == 503 and not res.content


def test_opt_in_preview_serves_home_next_to_official_routes(tmp_path, monkeypatch):
    """Exercise the same app factory, background lifecycle and mounts as rss-preview.cmd."""
    site = tmp_path / "data" / "rss-preview" / "site"
    site.mkdir(parents=True)
    (site / "index.html").write_text("<main>test-home</main>", encoding="utf-8")
    rig = Rig(
        tmp_path / "data" / "rss-local",
        {
            I: [article(I, title=TITLE)],
            C: [article(C, title=TITLE.replace("15 million", "15M"))],
            D: [article(D, i, title=f"Story {i}", at=NOW - i * M) for i in range(1, 7)],
            F: [],
        },
    )
    for key in rig.feeds:
        rig.run(key)
    monkeypatch.setattr(rss_service, "ROOT", tmp_path)
    monkeypatch.setattr(rss_service, "Service", lambda folder, enabled: rig.server)
    with TestClient(
        rss_service.preview(),
        base_url="http://127.0.0.1:8339",
        client=("127.0.0.1", 4123),
        headers=HEADERS,
    ) as c:
        assert c.get("/").text == "<main>test-home</main>"
        assert c.get("/events").status_code == 200
        assert c.get("/rss/home", headers={"host": "example.org"}).status_code == 400
        root = home(c)
        assert root.get("data-articles") == "8" and len(root.findall("article")) == 7
        assert len(root.findall("article")[0].findall("a")) == 2
        assert len(c.get("/rss").json()["items"]) == 5
        assert len(rig.calls) == 4
    assert not rig.server.home()[1].counts()["overlap"]
