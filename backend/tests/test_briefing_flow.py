"""No external key, production files, or downloaded documents needed."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import briefing_demo as demo
from app import company_knowledge as ck
from app.db import Database
from app.demo_matches import EVENT
from app.filing_index import FilingIndex
from app.rngd_answer import RngdAnswerer

BODY = {"ticker": "NVDA", "event_id": EVENT.event_id, "question": "왜 관련이 있어?"}
PATH = "/briefings?tickers=NVDA"


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    # Pin a synthetic layout in tests only. The CLI still requires the exact SEC digest.
    data = ck._encode((("Item 1", "Business"), *(("Item 1A", f"Risk {i}") for i in range(151))))
    digest = hashlib.sha256(data).hexdigest()
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({"snapshot_sha256": digest}))
    monkeypatch.setattr(ck, "LAYOUT", layout)
    monkeypatch.setattr(ck, "DEMO_PATH", tmp_path / "source.sqlite3")
    path = tmp_path / "source.sqlite3.filings" / (digest + ".json")
    path.parent.mkdir()
    path.write_bytes(data)
    return path


def counts(index):
    with index.db.transaction() as c:
        return [
            c.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            for name in (
                "articles",
                "events",
                "event_versions",
                "companies",
                "company_documents",
                "event_companies",
                "match_evidence",
                "model_calls",
            )
        ] + [index.collection.count()]


def check(client):
    assert client.get("/health").json()["filing_search"] == "ready"
    assert client.get("/companies").json() == [{"name_ko": "엔비디아", "ticker": "NVDA"}]
    assert client.get("/briefings").json()["items"] == []
    result = client.get(PATH).json()
    assert result["analysis_status"] == "ready"
    (card,) = result["items"]
    (match,) = card["matches"]
    assert match["relation"] == "indirect"
    event, filing = match["evidence"]
    assert event["url"] == demo.BIS and filing["url"] == ck.URL
    assert filing["part_id"] == "risk-151"
    first = client.post("/ask", json=BODY).json()
    assert first["answer_status"] == "answered" and first["answer"].startswith("[예시]")
    assert first["evidence"] == match["evidence"]
    history = [{"question": BODY["question"], "answer": first["answer"]}]
    for question, status, n in [
        ("그럼 확인할 점은?", "answered", 2),
        ("그러면 해당 제품의 수출이 중단됐어?", "insufficient_evidence", 0),
    ]:
        follow = client.post("/ask", json=dict(BODY, question=question, history=history)).json()
        assert follow["answer_status"] == status and len(follow["evidence"]) == n
    return card


def test_restart_outage_repair_and_idempotence(tmp_path, snapshot):
    folder = tmp_path / "demo"
    with demo.session(folder) as index, TestClient(demo.server(index)) as client:
        assert "관심 기업 브리핑" in client.get("/demo").text
        before = check(client)
        assert counts(index) == [1, 1, 1, 1, 1, 1, 1, 0, 152]
        index.collection.delete(ids=index.collection.get(limit=1, include=[])["ids"])
        assert client.get("/health").json()["filing_search"] == "unavailable"
        response = client.get("/events")
        assert response.status_code == 200 and response.json()["past"][0]["id"] == EVENT.event_id
        assert client.get(PATH).json()["items"] == [before]
        assert demo.prepare(index) == 1
        assert check(client) == before
    with demo.session(folder) as index, TestClient(demo.server(index)) as client:
        assert demo.prepare(index) == 0
        assert check(client) == before
        assert counts(index) == [1, 1, 1, 1, 1, 1, 1, 0, 152]
    assert not ck.DEMO_PATH.exists()


def test_wrong_hit_cannot_create_a_wrong_pair(tmp_path, snapshot, monkeypatch):
    folder = tmp_path / "demo"
    with monkeypatch.context() as patch:
        patch.setattr(FilingIndex, "search", lambda self, *a, **k: [ck.load_version(self.db, 1)[0]])
        with pytest.raises(RuntimeError, match="reviewed example"), demo.session(folder):
            pytest.fail("should refuse mismatched evidence")
    db = Database(folder / "briefing.sqlite3", demo=True)
    with db.transaction() as c:
        assert c.execute("SELECT state FROM event_companies").fetchone()[0] == "failed"
        assert c.execute("SELECT count(*) FROM match_evidence").fetchone()[0] == 0
    with demo.session(folder) as index:
        assert counts(index) == [1, 1, 1, 1, 1, 1, 1, 0, 152]


def test_missing_or_changed_snapshot(tmp_path, snapshot):
    snapshot.write_bytes(ck._encode((("Item 1", "Business"), ("Item 1A", "Changed"))))
    with pytest.raises(ValueError, match="Unexpected FY2023"), demo.session(tmp_path / "bad"):
        pytest.fail()
    snapshot.unlink()
    with pytest.raises(FileNotFoundError), demo.session(tmp_path / "missing"):
        pytest.fail()


def test_generated_company_history_and_citations(tmp_path, snapshot):
    prompts = []
    replies = iter([[2, 1], [1], [2, 2], [1, 3], [], None])

    def generate(text):
        prompts.append(json.loads(text.splitlines()[-1]))
        numbers = next(replies)
        return json.dumps(
            {
                "answer": "통제 기준 변경과 관련돼요." if numbers is not None else None,
                "citations": numbers or [],
            }
        )

    answerer = RngdAnswerer(SimpleNamespace(generate=generate))
    with (
        demo.session(tmp_path / "demo") as index,
        TestClient(demo.server(index, answerer=answerer)) as client,
    ):
        assert client.get("/demo").status_code == 404
        first = client.post("/ask", json=BODY).json()
        assert [e["kind"] for e in first["evidence"]] == ["event", "filing"]
        assert [f["number"] for f in prompts[0]["facts"]] == [1, 2]
        assert prompts[0]["facts"][1]["text"] == "Risk 150"
        assert "https://" not in json.dumps(prompts[0])
        history = [{"question": BODY["question"], "answer": first["answer"]}]
        for _ in range(5):
            result = client.post("/ask", json=dict(BODY, question="그럼 확인할 점은?", history=history))
            assert result.status_code == 200
            assert result.json()["answer_status"] == "insufficient_evidence"
            assert result.json()["evidence"] == []
        assert prompts[1]["history"] == history
        assert len(prompts) == 6
