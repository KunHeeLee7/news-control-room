"""No network or real filings. Use real persistent Chroma and SQLite in isolated fixtures."""

import json
from contextlib import closing
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from test_annual_setup import AT, Stub, sample

from app import db as storage
from app.filing_index import FilingIndex, IndexUnavailable, _id
from app.index_repair import repair
from app.main import create_app
from app.rngd import RngdClient, RngdSettings
from app.seed_demo import seed


def fail(_):
    pytest.fail("unexpected batch")


def open_index(db):
    return closing(FilingIndex(db, model="stub", dimension=16))


@pytest.fixture
def ready(tmp_path):
    db = seed(tmp_path / "test.sqlite3")
    parts, _, _ = sample(tmp_path, db)
    with open_index(db) as idx:
        assert repair(idx, Stub().embed_batch, budget=4)["status"] == "ready"
    return db, parts


@pytest.mark.parametrize(("model", "dim"), [("other", 16), ("stub", 32)])
def test_configuration_guard(ready, model, dim):
    db, _ = ready
    with pytest.raises(ValueError, match="configuration changed"):
        FilingIndex(db, model=model, dimension=dim)
    with open_index(db) as idx:
        assert idx.collection.count() == 64
        assert repair(idx, fail, budget=0)["max_calls"] == 0


@pytest.mark.parametrize("mode", ["missing", "evidence", "checksum", "vector"])
def test_fail_closed_and_recover_one(ready, mode):
    db, parts = ready
    key = _id(parts[0])
    with open_index(db) as idx, TestClient(create_app(db)) as client:
        before = client.get("/events")
        assert before.status_code == 200 and before.json()["fresh"]
        if mode == "missing":
            idx.collection.delete(ids=[key])
        elif mode == "evidence":
            idx.collection.update(ids=[key], metadatas=[{"junk": "untrusted"}])
        else:
            idx.collection.update(ids=[key], embeddings=[[float(mode == "checksum")] + [0.0] * 15])
        with pytest.raises(IndexUnavailable):
            idx.search([1.0] * 16, company_id="aapl", event_at=parts[0].published_at)
        after = client.get("/events")
        assert after.status_code == 200
        first, last = before.json(), after.json()
        assert storage.time_of(last.pop("checked_at")) >= storage.time_of(first.pop("checked_at"))
        assert first == last
        plan = repair(idx, None, budget=0)
        assert plan["rows"][0]["errors"] == {mode: 1}
        assert plan["max_calls"] == 1 and plan["attempts"] == 0
        requests = []

        def embed(texts):
            requests.extend(texts)
            return Stub().embed_batch(texts)

        result = repair(idx, embed, budget=1)
        assert requests == [parts[0].text] and result["status"] == "ready"
        assert result["rows"][0]["written"] == 1
    with open_index(db) as idx:
        assert repair(idx, fail, budget=0)["status"] == "ready"
        assert idx.search([1.0] * 16, company_id="aapl", event_at=parts[0].published_at)


@pytest.mark.parametrize("target", ["snapshot", "receipt"])
def test_damaged_source_or_receipt(ready, target):
    db, parts = ready
    with open_index(db) as idx:
        p = (
            idx._receipt(parts[0])
            if target == "receipt"
            else next(db.path.parent.glob("*.sqlite3.filings/*.json"))
        )
        p.write_bytes(b"broken")
        result = repair(idx, fail, budget=4)
        assert (
            result["status"] == "incomplete" and result["rows"][0]["state"] == "source_or_receipt_error"
        )
        with pytest.raises(IndexUnavailable):
            idx.search([1.0] * 16, company_id="aapl", event_at=parts[0].published_at)
        assert idx.collection.count() == 64


def test_persist_budget_progress(ready, tmp_path):
    db, parts = ready
    path = tmp_path / "report.json"
    with open_index(db) as idx:
        idx.collection.delete(ids=[_id(p) for p in parts[:17]])
        result = repair(idx, Stub().embed_batch, budget=1, output=path)
        assert result == json.loads(path.read_text())
        assert result["stop"] == "round_budget" and result["rows"][0]["done"] == 63
        assert result["inputs"] == 16 and result["max_calls"] == 2
    with open_index(db) as idx:
        result = repair(idx, Stub().embed_batch, budget=1)
        assert result["inputs"] == 1 and result["status"] == "ready"


@pytest.mark.parametrize("blocked", ["daily", "http429"])
def test_budget_ledger_and_retry_next_window(tmp_path, monkeypatch, blocked):
    db = storage.Database(tmp_path / "db.sqlite3")
    parts, _, _ = sample(tmp_path, db)
    requests = []
    now = [AT]
    original = storage.time_of
    monkeypatch.setattr(
        storage, "time_of", lambda value=None: original(value) if value is not None else now[0]
    )
    cfg = RngdSettings(
        "https://example.org/v1",
        "fixture-key",
        "model",
        "stub",
        16,
        5,
        daily_limit=1 if blocked == "daily" else 20,
        max_retries=0,
    )

    def reply(req):
        texts = json.loads(req.content)["input"]
        requests.append(texts)
        if blocked == "http429" and len(requests) == 2:
            return httpx.Response(429, headers={"retry-after": "60"})
        return httpx.Response(
            200, json={"data": [{"index": i, "embedding": Stub().embed(t)} for i, t in enumerate(texts)]}
        )

    client = RngdClient(cfg, db=db, transport=httpx.MockTransport(reply))
    with open_index(db) as idx:
        idx.index_version("aapl", parts[0].document_id, 1, embed=Stub().embed)
        idx.collection.delete(ids=[_id(p) for p in parts[:17]])
        result = repair(idx, client.embed_batch, budget=10)
        assert result["stop"] == ("quota_exhausted" if blocked == "daily" else "retry_deferred")
        assert result["successful"] == 1 and result["rows"][0]["done"] == 63
        if blocked == "daily":
            assert repair(idx, client.embed_batch, budget=1)["stop"] == "quota_exhausted"
            assert len(requests) == 1
    now[0] += timedelta(days=1)
    with open_index(db) as idx:
        result = repair(idx, client.embed_batch, budget=10)
        assert result["inputs"] == 1 and result["status"] == "ready"
        assert requests[0] + requests[-1] == [p.text for p in parts[:17]]
        with db.transaction() as c:
            assert c.execute("select count(*) from model_calls").fetchone()[0] == len(requests)
            assert c.execute("select count(*) from model_calls where outcome='ok'").fetchone()[0] == 2


@pytest.mark.parametrize(
    ("key", "value"), [("RNGD_EMBEDDING_MODEL", "another-model"), ("RNGD_EMBEDDING_DIM", "1024")]
)
def test_partial_configuration_stops_before_key_or_db(tmp_path, monkeypatch, key, value):
    import sys

    from app import annual_setup, index_repair

    monkeypatch.setattr(annual_setup, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(annual_setup, "secret", fail)
    for field in ("RNGD_EMBEDDING_MODEL", "RNGD_EMBEDDING_DIM"):
        monkeypatch.delenv(field, raising=False)
    annual_setup.check_embedding_config()
    monkeypatch.setenv(key, value)
    with pytest.raises(annual_setup.Problem, match="unexpected_configuration"):
        annual_setup.live_client()
    monkeypatch.setattr(sys, "argv", ["index_repair", "--plan"])
    monkeypatch.setattr(index_repair, "HOME", tmp_path)
    assert index_repair.main() == 2 and not list(tmp_path.iterdir())


def test_malformed_checksum_file_cannot_force_reembedding(ready):
    db, parts = ready
    with open_index(db) as idx:
        idx._receipt(parts[0]).write_text('{"wrong":"key"}')
        result = repair(idx, fail, budget=200)
        assert result["rows"][0]["state"] == "source_or_receipt_error"
        assert result["attempts"] == 0


@pytest.mark.parametrize("loss", ["recoverable", "both", "damaged", "changed_vector", "partial"])
def test_service_never_certifies_unchecked_vector(tmp_path, loss):
    db = storage.Database(tmp_path / "news.sqlite3")
    parts, _, _ = sample(tmp_path, db)
    with open_index(db) as idx:
        idx.index_version("aapl", parts[0].document_id, 1, embed=Stub().embed)
        key = _id(parts[0])
        path = idx._receipt(parts[0])
        spare = idx._spare(path)
        previous = path.read_bytes()
        if loss == "partial":
            spare.unlink()
            assert repair(idx, fail, budget=0)["status"] == "ready"
            assert spare.exists()
        path.unlink()
        if loss == "damaged":
            data = json.loads(spare.read_bytes())
            data["sums"][key] = "0" * 64
            spare.write_text(json.dumps(data))
        elif loss == "both":
            spare.unlink()
        if loss in ("changed_vector", "both", "damaged"):
            idx.collection.update(ids=[key], embeddings=[[1.0] + [0.0] * 15])
        plan = repair(idx, None, budget=0)
        assert plan["status"] == "incomplete" and not path.exists()
        requests = []

        def send(texts):
            requests.extend(texts)
            return Stub().embed_batch(texts)

        result = repair(idx, send, budget=5)
        if loss in ("both", "damaged"):
            assert result["status"] == "incomplete" and not requests and not path.exists()
            assert result["rows"][0]["issue"] == "checksums"
            with pytest.raises(IndexUnavailable):
                idx.search([1.0] * 16, company_id="aapl", event_at=parts[0].published_at)
            return
        assert result["status"] == "ready" and json.loads(path.read_bytes()) == json.loads(previous)
        assert requests == ([parts[0].text] if loss == "changed_vector" else [])
        assert repair(idx, fail, budget=0)["status"] == "ready"
