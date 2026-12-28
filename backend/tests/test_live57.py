"""Exercise the real /ask route and trial limits with offline model responses."""

import json

import pytest
from fastapi.testclient import TestClient
from test_live55 import ANSWER, CARD, JUDGE, LABEL, model, source
from test_live55 import experiment as offline_index  # noqa: F401

from app import live55, live57
from app.db import Database


@pytest.mark.parametrize("case", ["distinct", "uncited", "repeat"])
def test_browser_trial(request, tmp_path, case):
    db, index, ledger = request.getfixturevalue("offline_index")
    # Same registered fixture, but production answer labeling on a temporary database.
    with db.transaction(write=True) as c:
        c.execute("UPDATE service_state SET mode='live'")
    db = Database(db.path)
    followup = {
        "distinct": ANSWER | {"answer": "공시 당시 제품에 수출 허가가 필요했습니다."},
        "uncited": ANSWER | {"citations": []},
        "repeat": ANSWER | {"answer": ANSWER["answer"].replace(" ", "  ")},
    }[case]
    replies = [LABEL, CARD, "embed", JUDGE, ANSWER, followup]
    client = model(ledger, replies)
    report = {}
    live55.prepare_event(db, index, source(), client, report)
    with TestClient(live57.create_app(db)) as api:
        pair = live55.check_card(api, report["saved"], report["top5"], report)
    assert len(client.ids) == 4 and all(report["missing"].values())
    path = tmp_path / "result.json"
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("test")
    app = live57.browser_app(db, client, report, path, site)
    with TestClient(app, base_url=live57.ORIGIN) as ui:
        assert ui.get("/").text == "test"
        assert ui.get("/companies").status_code == 200
        body = {
            "event_id": report["saved"]["event_id"],
            "ticker": "NVDA",
            "question": live57.QUESTIONS[0],
            "history": [],
        }
        assert ui.post("/ask", json=body).status_code == 403
        ui.headers["origin"] = live57.ORIGIN
        assert ui.post("/ask", json=body | {"ticker": "OTHER"}).status_code == 422
        assert ui.post("/ask", json=body | {"question": "wrong"}).status_code == 422
        assert ui.post("/ask", json=body, headers={"host": "other.test"}).status_code == 400
        assert len(client.ids) == 4
        # The screen reads the answer as it is written.
        lines = ui.post("/ask/stream", json=body).raise_for_status().text.splitlines()
        first = json.loads(lines[-1])["result"]
        assert first["evidence"] == pair and not first["answer"].startswith("[예시]")
        assert ui.post("/ask", json=body).status_code == 422
        body["history"] = [{"question": body["question"], "answer": first["answer"]}]
        body["question"] = live57.QUESTIONS[1]
        second = ui.post("/ask", json=body).raise_for_status().json()
        assert (second["evidence"] == pair) == (case != "uncited")
        assert ui.post("/ask", json=body).status_code == 409
    final = json.loads(path.read_text(encoding="utf-8"))
    assert final["checks_passed"] == (case == "distinct") and len(final["calls"]) == 6
    assert final["turns"][1]["repeated"] == (case == "repeat")
    assert [t["history"] for t in final["turns"]] == [0, 1]
    assert client.settings.api_key not in path.read_text(encoding="utf-8")
