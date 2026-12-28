"""One-item server worker. All outbound model traffic is a checked mock transport."""

import json
import sqlite3
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from match_cases import register
from test_migration import v1

from app.classify import COMPANY_LABEL
from app.db import Database, StaleWork, time_of
from app.filing_index import FilingIndex
from app.main import create_app
from app.pipeline import NewsWorker, SourceScope
from app.rngd import RngdSettings

T = time_of("2026-11-18T14:00:00Z")
CFG = RngdSettings("https://rngd.test/v1", "dummy-key", "gen", "emb", 3, 5, max_retries=0)
LABEL = {"us_economy": True, "type": "발표", "topic": "없음", "period": "없음"}
CARD = {
    "title_ko": "미국 수출 규정 변경",
    "summary_ko": "수출 기준이 달라졌습니다.",
    "key_label": "적용 대상",
    "key_value": "반도체",
    "why_ko": "수출 요건이 바뀝니다.",
    "good_ko": "확인 필요",
    "worry_ko": "수출 조건 확인 필요",
    "importance": 4,
    "importance_reason": "여러 기업이 관련됩니다.",
}
DUP = {"event": 1, "relation": "중복"}
FOLLOW = {"event": 1, "relation": "후속"}
JUDGE = {
    "relation": "indirect",
    "candidate_numbers": [1],
    "reason_ko": "수출 조건이 바뀌었습니다.",
    "unknown_ko": "영향은 추가 확인이 필요합니다.",
}
VECTOR = [1, 0, 0]


@pytest.fixture
def db(tmp_path):
    store = Database(tmp_path / "news.db", demo=True)
    register(store)
    store.source("Agency", "official", "https://example.org/a", 1)
    store.source("News", "news", "https://example.org/n", 15)
    yield store
    with store.transaction() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.fixture
def index(db):
    idx = FilingIndex(db, model="emb", dimension=3)
    try:
        idx.index_version("chip", "report", 1, embed=lambda _: VECTOR)
        yield idx
    finally:
        idx.close()


class Stub:
    def __init__(self):
        self.replies = []
        self.requests = []

    def send(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        value = self.replies.pop(0)
        if request.url.path.endswith("/embeddings"):
            assert value == VECTOR
            return httpx.Response(200, json={"data": [{"embedding": value}]})
        if isinstance(value, int):
            return httpx.Response(value)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(value)}}]})

    def worker(self, db, *, companies=("chip",), settings=CFG, **kwargs):
        return NewsWorker(
            db, settings, company_ids=companies, transport=httpx.MockTransport(self.send), **kwargs
        )


def add(db, name, source=1, when=T, body="Trade policy. " * 55):
    item = {
        "title": name,
        "publisher": "Official" if source == 1 else "Paper",
        "url": "https://example.org/" + name.replace(" ", "-"),
        "published_at": when,
        "body": body if source == 1 else None,
    }
    return db.save_batch(source, [item], now=T)


def rows(db, sql):
    with db.transaction() as c:
        return [tuple(x) for x in c.execute(sql)]


def test_pipeline_uses_real_filing_index_and_public_api(db, index):
    stub = Stub()
    worker = stub.worker(db, index=index, companies=["chip", "chip"])
    add(db, "Export rule")
    stub.replies.extend([LABEL, CARD, VECTOR, JUDGE])
    saved = worker.run_once(now=T)
    assert (saved["action"], saved["revision"], saved["companies"]) == ("create", 1, {"chip": "done"})
    body = {"event_id": saved["event_id"], "ticker": "CHIP", "question": "왜 관련이 있어?"}

    with TestClient(create_app(db)) as api:

        def check(aid):
            items = api.get("/briefings?tickers=CHIP").json()["items"]
            assert len(items) == 1
            reply = api.post("/ask", json=body).json()
            assert reply["answer_status"] == "answered"
            assert reply["evidence"] == items[0]["matches"][0]["evidence"]
            assert len(reply["evidence"]) == 2 and reply["evidence"][0]["article_id"] == aid

        check(1)
        add(db, "Same report", source=2)
        stub.replies.extend([LABEL, DUP])
        duplicate = worker.run_once(now=T)
        assert (duplicate["action"], duplicate["revision"], duplicate["companies"]) == ("attach", 1, {})
        check(1)
        add(db, "Revision")
        stub.replies.extend([LABEL, FOLLOW, CARD | {"title_ko": "미국 수출 규정 정정"}, VECTOR, JUDGE])
        later = worker.run_once(now=T)
        assert (later["action"], later["revision"], later["companies"]) == (
            "update",
            2,
            {"chip": "done"},
        )
        check(3)
    assert add(db, "Revision") == {"new": [], "changed": []}
    assert stub.worker(db, index=index).run_once(now=T) is None
    assert len(stub.requests) == len(rows(db, "SELECT id FROM model_calls")) == 11
    assert len([p for p in stub.requests if "input" in p]) == 2
    assert index.collection.count() == 2
    assert rows(db, "SELECT action,model,prompt_version FROM event_versions ORDER BY revision") == [
        ("create", "gen", "news-card-v4"),
        ("update", "gen", "news-card-v4"),
    ]
    assert not stub.replies


@pytest.mark.parametrize("kind,us", [("해설", True), ("시장", True), ("예고", True), ("발표", False)])
def test_excluded_never_reclaimed(db, kind, us):
    stub = Stub()
    add(db, "comment", 2)
    stub.replies.append(LABEL | {"type": kind, "us_economy": us})
    worker = stub.worker(db)
    assert worker.run_once(now=T)["state"] == "excluded"
    assert worker.run_once(now=T + timedelta(days=4)) is None
    assert rows(db, "SELECT state,tries,event_id,lease_until,last_error FROM articles") == [
        ("excluded", 1, None, None, None)
    ]
    assert len(stub.requests) == 1 and not rows(db, "SELECT * FROM events")
    with pytest.raises(StaleWork):
        db.exclude_article(1, 1, now=T)


@pytest.mark.parametrize(
    "bad",
    [
        {"title_ko": "수출 증가율 12%"},
        {"key_value": "2.5%"},
        {"key_value": "3.2%p"},
        {"summary_ko": "변동 폭은 3.2%포인트입니다."},
        {"key_value": "-3.2%"},
        {"summary_ko": "발표일은 12월입니다."},
        {"importance": True},
        {"importance": 6},
        {"url": "https://example.org"},
        {"title_ko": "<script>문자</script>"},
        {"key_value": " "},
    ],
)
def test_bad_card_is_never_published_and_retry_is_bounded(db, bad):
    stub = Stub()
    add(db, "Sales rose 3.2%", 2)
    worker = stub.worker(db)
    for n in range(3):
        stub.replies.extend([LABEL, CARD | bad, CARD | bad])
        result = worker.run_once(now=T + timedelta(minutes=n))
        assert result["reason"] == "invalid_card"
        assert result["state"] == ("pending" if n < 2 else "failed")
        assert worker.run_once(now=T + timedelta(minutes=n)) is None
    assert not rows(db, "SELECT id FROM events")
    assert rows(db, "SELECT tries,last_error FROM articles") == [(3, "invalid_card")]


def test_corrected_card_scope_and_company_policy(db):
    add(db, "Quarterly sales up 3.2%")
    stub = Stub()
    worker = stub.worker(db, sources={1: SourceScope(country="US", company_id="chip")})
    stub.replies.extend([LABEL, CARD | {"key_value": "9%"}, CARD | {"key_value": "3.2%"}])
    result = worker.run_once(now=T)
    assert stub.requests[0]["messages"][0]["content"] == COMPANY_LABEL
    assert rows(db, "SELECT country,institution,key_value FROM events") == [
        ("US", "issuer:chip", "3.2%")
    ]
    assert result["companies"] == {"chip": "pending"}  # wait for the missing index
    assert list(worker.waiting().values()) == ["index_unavailable"]
    assert not worker.resume_one()
    assert rows(db, "SELECT relation FROM event_companies") == [(None,)]
    with TestClient(create_app(db)) as api:
        assert api.get("/events").status_code == 200
        assert api.get("/events/" + result["event_id"]).status_code == 200
        assert not api.get("/briefings?tickers=CHIP").json()["items"]
    add(db, "Commentary")
    stub.replies.append(LABEL | {"type": "해설"})
    assert worker.run_once(now=T)["state"] == "excluded"


def test_promotion_and_short_follow_up(db):
    stub = Stub()
    worker = stub.worker(db)
    add(db, "First", 2)
    stub.replies.extend([LABEL, CARD])
    assert worker.run_once(now=T)["revision"] == 1
    add(db, "Official", 1, when=T - timedelta(hours=1))
    stub.replies.extend([LABEL, DUP, CARD])
    assert worker.run_once(now=T)["action"] == "promote"
    add(db, "Brief", 1, body="Too short")
    stub.replies.extend([LABEL, FOLLOW, CARD])
    result = worker.run_once(now=T)
    assert (result["action"], result["revision"], result["companies"]) == ("attach", 2, {})
    assert rows(db, "SELECT revision FROM event_companies ORDER BY revision") == [(1,), (2,)]


def test_commit_interruption_and_shared_embedding(db, index, monkeypatch):
    register(db, "cars", "car-doc")
    index.index_version("cars", "car-doc", 1, embed=lambda _: VECTOR)
    stub = Stub()
    worker = stub.worker(db, companies=["chip", "cars"], index=index)

    def stop(*args):
        raise RuntimeError("power loss")

    monkeypatch.setattr(worker, "_analyze", stop)
    add(db, "Rule")
    stub.replies.extend([LABEL, CARD])
    with pytest.raises(RuntimeError, match="power loss"):
        worker.run_once(now=T)
    assert rows(db, "SELECT state FROM articles") == [("done",)]
    worker = stub.worker(db, companies=["chip", "cars"], index=index)
    stub.replies.extend([VECTOR, JUDGE, JUDGE])
    result = worker.run_once(now=T)
    assert result["state"] == "resumed" and result["companies"] == {"chip": "done", "cars": "done"}
    assert worker.run_once(now=T) is None and len(stub.requests) == 5
    assert rows(db, "SELECT count(*) FROM events") == [(1,)]


def test_no_eligible_filing_waits_without_model_calls(db):
    register(db, "cars", "car-doc", when="2026-12-20T00:00:00Z")
    stub = Stub()
    worker = stub.worker(db, companies=["cars"])
    add(db, "Export rules")
    stub.replies.extend([LABEL, CARD])
    assert worker.run_once(now=T)["companies"] == {"cars": "pending"}
    assert list(worker.waiting().values()) == ["future_only"]
    assert worker.run_once(now=T) is None and len(stub.requests) == 2


def test_invalid_update_keeps_published_version(db):
    stub = Stub()
    worker = stub.worker(db)
    add(db, "Released")
    stub.replies.extend([LABEL, CARD])
    worker.run_once(now=T)
    add(db, "Correction")
    stub.replies.extend([LABEL, FOLLOW, {}, {}])
    assert worker.run_once(now=T)["state"] == "pending"
    assert rows(db, "SELECT revision,title_ko FROM events") == [(1, CARD["title_ko"])]
    assert rows(db, "SELECT count(*) FROM event_versions") == [(1,)]


def test_no_slot_and_no_false_completion(db):
    add(db, "Pending")
    stub = Stub()
    worker = stub.worker(db, settings=replace(CFG, daily_limit=0))
    result = worker.run_once(now=T)
    assert result["reason"] == "quota_exhausted" and result["state"] == "pending"
    assert not stub.requests and not rows(db, "SELECT * FROM events")


def test_reject_unknown_or_untrusted_config(db, tmp_path):
    stub = Stub()
    with pytest.raises(ValueError, match="official"):
        stub.worker(db, sources={2: SourceScope(company_id="chip")})
    with pytest.raises(ValueError, match="Unknown company"):
        stub.worker(db, companies=["unknown"])
    with pytest.raises(ValueError, match="selected"):
        stub.worker(db, sources={1: SourceScope(company_id="other")})
    with pytest.raises(ValueError, match="v4"):
        stub.worker(v1(tmp_path / "legacy.db"), companies=[])
    assert not stub.requests


def test_schema_exclusion_constraint_and_backup(db, tmp_path):
    add(db, "Excluded")
    job = db.claim_next(T)
    db.exclude_article(job["article_id"], job["tries"], now=T)
    with pytest.raises(sqlite3.IntegrityError), db.transaction(True) as c:
        c.execute("UPDATE articles SET last_error='error'")
    copy = tmp_path / "backup.db"
    db.backup(copy)
    restored = Database.restore(copy, tmp_path / "restored.db", demo=True)
    assert not restored.claim_next(T + timedelta(days=1))
    assert rows(restored, "SELECT state FROM articles") == [("excluded",)]


def test_first_error_names_field_without_leaking_model_text(db):
    add(db, "Gas stocks", body="Inventories of 3,810 billion cubic feet were above normal.")
    client = Stub()
    client.replies = [
        LABEL,
        dict(CARD, why_ko="비공개값 9234억 달러"),
        dict(CARD, title_ko="천연가스 재고 증가", summary_ko="재고는 3810 Bcf로 평균 이상입니다."),
    ]
    worker = client.worker(db, companies=())
    assert worker.run_once(now=T)["action"] == "create"
    assert worker.run_once(now=T) is None
    assert rows(db, "SELECT count(*) FROM event_versions") == [(1,)]
    diag = worker.diagnostics[0]
    assert diag["code"] == "unsupported_number" and diag["field"] == "why_ko"
    retry = json.dumps(client.requests[2], ensure_ascii=False)
    assert "why_ko에 원문과 대조할 수 없는 수치" in retry
    assert "9234" not in retry + str(diag) and "비공개값" not in retry + str(diag)
    assert len(client.requests) == 3
