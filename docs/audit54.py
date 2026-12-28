"""5.4 · Isolated copies only. Use ce6a802 alone or combined with aac0326."""

import hashlib
import json
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import company_knowledge as ck
from app.ask import demo_answer
from app.classify import Label, Match, label_article, match_event
from app.db import Database, StaleCandidate, time_of
from app.main import create_app
from app.match_jobs import ensure_match
from app.rngd import RngdClient, RngdError, RngdSettings

T = time_of("2026-11-17T14:00:00Z")
SALES = {"indicator": "소매판매", "period_key": "2026-10"}


def register(db):
    data = ck._encode((("Item 1", "Retail"), ("Item 1A", "Retail demand and sales")))
    digest = hashlib.sha256(data).hexdigest()
    ck._store(ck._snapshot(db, digest), data)
    with db.transaction(write=True) as c:
        c.execute("INSERT INTO companies VALUES('chip','CHIP','시험기업','Chip','[]')")
        c.execute(
            """INSERT INTO company_documents VALUES(
            'report',1,'chip','https://example.org/report','2026-01-01T00:00:00Z',?)""",
            (digest,),
        )


class Probe:
    """Simulate retrieval and generation, exercise real revision and evidence checks."""

    def __init__(self, db):
        self.db = db
        self.searches = self.calls = 0

    def lookup(self, *, company_id, event_at):
        self.searches += 1
        return ck.load_version(self.db, 1, company_id=company_id, document_id="report")

    def generate(self, prompt):
        self.calls += 1
        return json.dumps(
            {
                "relation": "indirect",
                "reason_ko": "소매판매와 시험 기업의 수요가 관련됩니다.",
                "unknown_ko": "실제 영향은 추가 확인이 필요합니다.",
                "candidate_numbers": [1],
            }
        )

    def run(self, revision=1):
        return ensure_match(
            self.db, "rule", revision, "chip", lookup=self.lookup, generate=self.generate
        )


@pytest.fixture
def model(db):
    sent, replies = [], []

    def send(request):
        sent.append(request.url.path)
        value = replies.pop(0)
        text = value if isinstance(value, str) else json.dumps(value)
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    cfg = RngdSettings("https://rngd.test/v1", "dummy-key", "gen", "emb", 3, 5, max_retries=0)
    client = RngdClient(cfg, db=db, transport=httpx.MockTransport(send))
    client.sent, client.replies = sent, replies
    return client


def answer(topic="없음", period="없음", kind="발표", us=True):
    return {"us_economy": us, "topic": topic, "period": period, "type": kind}


def claim(db, title, *, days=0, news=True, body="x" * 650):
    when = T + timedelta(days=days)
    key = hashlib.sha256(title.encode()).hexdigest()
    item = {
        "title": title,
        "publisher": "News" if news else "Census",
        "published_at": when,
        "url": f"https://example.org/{key}",
        "body": None if news else body,
    }
    db.save_batch(2 if news else 1, [item], now=max(T + timedelta(days=30), when))
    return db.claim_next(T + timedelta(days=30))


def apply(db, job, match, topic, name=None):
    card = {
        "title_ko": "소매판매 동향",
        "summary_ko": "소매판매 자료가 나왔습니다.",
        "key_label": "소매판매",
        "key_value": "자료",
        "why_ko": "수요",
        "good_ko": "미정",
        "worry_ko": "미정",
        "importance": 4,
        "importance_reason": "소비 동향",
    } | topic
    decision = {
        "action": match.action,
        "relation": match.relation,
        "target_event_id": match.event_id,
        "card": card,
    }
    return db.apply_result(
        job["article_id"],
        job["tries"],
        decision,
        T + timedelta(days=30),
        new_id=name,
        candidates=match.candidates,
    )


def put(db, name, days, topic):
    apply(db, claim(db, name, days=days), Match("create", "신규"), topic, name)


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "audit.sqlite3", demo=True)
    database.source("Census", "official", "https://example.org/official", 1)
    database.source("News", "news", "https://example.org/news", 15)
    return database


def rows(db, sql):
    with db.transaction() as c:
        return [tuple(r) for r in c.execute(sql)]


@pytest.fixture(autouse=True)
def integrity(db):
    yield
    assert rows(db, "pragma foreign_key_check") == []
    assert rows(db, "pragma integrity_check") == [("ok",)]


def sale(db, model, title, *, day=0, news=True, period="2026-10", reply=None, body="x" * 650):
    job = claim(db, title, days=day, news=news, body=body)
    model.replies.append(answer("소매판매", period))
    label = label_article(model, job)
    assert label.is_event and label.period_key == period
    if reply:
        model.replies.append({"event": 1, "relation": reply})
    m = match_event(db, model, job, label)
    return job, m


def test_versions_and_api(db, model):
    register(db)
    job, m = sale(db, model, "October sales", news=False)
    assert m.action == "create"
    apply(db, job, m, SALES, "rule")
    judge = Probe(db)
    assert judge.run()
    provider = Mock(wraps=demo_answer)
    body = {"ticker": "CHIP", "event_id": "rule", "question": "왜 관련이 있어?"}
    with TestClient(create_app(db, answerer=provider)) as api:

        def check(n):
            response = api.get("/briefings?tickers=CHIP")
            assert response.status_code == 200
            items = response.json()["items"]
            result = api.post("/ask", json=body)
            assert result.status_code == 200
            data = result.json()
            if not n:
                assert not items and not data["evidence"]
                assert data["answer_status"] == "insufficient_evidence"
            else:
                assert len(items) == 1 and data["answer_status"] == "answered"
                assert data["revision"] == n and len(data["evidence"]) == 2
                assert items[0]["matches"][0]["evidence"] == data["evidence"]
            return data

        first = check(1)
        job, m = sale(db, model, "October sales repeated", day=1)
        assert m.action == "attach" and m.how == "label"
        assert apply(db, job, m, SALES)["revision"] == 1
        assert rows(db, "select count(*) from articles where event_id='rule'") == [(2,)]
        assert judge.run() and (judge.searches, judge.calls) == (1, 1)
        assert check(1)["evidence"] == first["evidence"]
        job, m = sale(db, model, "October sales revised", news=False, day=2, reply="후속")
        assert apply(db, job, m, SALES | {"title_ko": "10월 소매판매 수정치"})["revision"] == 2
        body["history"] = [{"question": body["question"], "answer": first["answer"]}]
        check(0)
        assert provider.call_count == 2
        assert judge.run() is None
        assert judge.run(2)
        assert (judge.searches, judge.calls) == (2, 2)
        assert check(2)["evidence"][0]["article_id"] == job["article_id"]
        assert provider.call_args.args[0].history == ()
        assert rows(db, "select revision,action from event_versions order by revision") == [
            (1, "create"),
            (2, "update"),
        ]
        assert len(model.sent) == len(rows(db, "select id from model_calls")) == 4
        assert not model.replies


def test_race_and_other_period(db, model):
    a, b = (sale(db, model, f"October sales {i}") for i in (1, 2))
    apply(db, *a, SALES, "oct")
    with pytest.raises(StaleCandidate):
        apply(db, *b, SALES, "race")
    assert rows(db, "select id from events") == [("oct",)]
    assert rows(db, "select state,event_id from articles where id=2") == [("processing", None)]
    retry = match_event(db, model, b[0], Label(True, "발표", **SALES))
    apply(db, b[0], retry, SALES)
    third = sale(db, model, "November sales", period="2026-11", day=20)
    assert third[1].action == "create"
    apply(db, *third, SALES | {"period_key": "2026-11"}, "nov")
    assert sorted(rows(db, "select id,revision from events")) == [("nov", 1), ("oct", 1)]


@pytest.mark.parametrize("first,status", [("bad-json", "error"), (503, "error"), ("timeout", "timeout")])
def test_calls(db, model, first, status):
    put(db, "base", 0, SALES)
    requests = []

    def send(request):
        requests.append(request.url.path)
        if len(requests) == 1 and first == "timeout":
            raise httpx.ReadTimeout("test", request=request)
        if len(requests) == 1 and first == 503:
            return httpx.Response(503)
        text = "bad" if len(requests) == 1 else json.dumps(answer())
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    settings = replace(model.settings, daily_limit=2, max_retries=1)
    client = RngdClient(settings, db=db, transport=httpx.MockTransport(send))
    job = claim(db, "Trade announcement", days=1)
    label = label_article(client, job)
    assert label.is_event
    with pytest.raises(RngdError, match="quota_exhausted"):
        match_event(db, client, job, label)
    assert len(requests) == 2
    assert sorted(rows(db, "select outcome from model_calls")) == sorted([(status,), ("ok",)])
    assert rows(db, "select id,revision from events") == [("base", 1)]
    with TestClient(create_app(db)) as api:
        assert api.get("/events").status_code == 200
        assert api.get("/events/base").status_code == 200


@pytest.mark.parametrize("key,value", [("country", "영국"), ("institution", "다른 기관")])
def test_scope(db, model, key, value):
    put(db, "foreign", 0, SALES | {key: value})
    job, m = sale(db, model, "US October retail sales", day=1)
    result = apply(db, job, m, SALES, "us")
    assert result["event_id"] != "foreign", result


def test_scope_with_metadata(db, model):
    put(db, "foreign", 0, SALES | {"country": "영국"})
    job, m = sale(db, model, "US October retail sales", day=1)
    with pytest.raises(ValueError, match="Conflicting event metadata"):
        apply(db, job, m, SALES | {"country": "미국"})
    assert rows(db, "select state,event_id from articles where id=2") == [("processing", None)]


@pytest.mark.parametrize("exact", [True, False])
def test_as_of(db, model, exact):
    put(db, "later", 1, SALES)
    topic = SALES if exact else {}
    candidates = db.compare_candidates(T, **topic)
    assert not candidates, candidates


def test_rejected_label_lease(db, model):
    job = claim(db, "Market commentary")
    model.replies.append(answer(kind="해설"))
    assert not label_article(model, job).is_event
    second = db.claim_next(job["lease_until"])
    assert second["article_id"] == job["article_id"] and second["tries"] == 2
    third = db.claim_next(second["lease_until"])
    assert db.claim_next(third["lease_until"]) is None
    assert rows(db, "select state,last_error from articles") == [("failed", "lease_expired")]


def test_short_follow_up(db, model):
    apply(db, *sale(db, model, "October sales", news=False), SALES, "rule")
    job, m = sale(db, model, "October revised", day=1, news=False, reply="후속", body="x" * 599)
    result = apply(db, job, m, SALES)
    assert result["action"] == "attach" and result["revision"] == 1
    # relation records the proposed follow-up, not proof of a revised card.
    assert rows(db, "select relation from articles where id=2") == [("후속",)]
    assert rows(db, "select count(*) from event_versions") == [(1,)]


def test_forced_replay(db, model):
    apply(db, *sale(db, model, "October sales", news=False), SALES, "rule")
    job, m = sale(db, model, "October sales new edition", day=1, news=False, reply="후속")
    apply(db, job, m, SALES)
    assert db.save_batch(job["source_id"], [job], now=job["published_at"]) == {"new": [], "changed": []}
    assert db.claim_next(T + timedelta(days=30)) is None
    assert rows(db, "select count(*) from event_versions") == [(2,)]


def test_policy_race(db, model):
    # Both workers saw an empty list before either card was committed.
    jobs = [
        claim(db, "US export control amendment", news=False),
        claim(db, "US export control amendment reported"),
    ]
    model.replies.extend([answer(), answer()])
    matches = [match_event(db, model, j, label_article(model, j)) for j in jobs]
    assert all(m.action == "create" and m.candidates == [] for m in matches)
    card = {"title_ko": "미국 수출 통제 변경", "summary_ko": "미국이 수출 통제를 변경했다."}
    apply(db, jobs[0], matches[0], card, "one")
    try:
        apply(db, jobs[1], matches[1], card, "two")
    except StaleCandidate:
        pass
    assert rows(db, "select count(*) from events") == [(1,)]


def test_sequential_policy(db, model):
    model.replies.extend([answer(), answer(), {"event": 1, "relation": "중복"}])
    card = {"title_ko": "미국 수출 통제 변경", "summary_ko": "미국이 수출 통제를 변경했다."}
    for n in range(2):
        job = claim(db, f"US export control amendment {n}", news=bool(n))
        m = match_event(db, model, job, label_article(model, job))
        apply(db, job, m, card, f"rule{n}")
    assert rows(db, "select id,revision from events") == [("rule0", 1)]
    assert len(model.sent) == 3


def test_late_official_promotion(db, model):
    apply(db, *sale(db, model, "October sales", day=1), SALES, "news")
    job, m = sale(db, model, "October release", news=False, day=0)
    assert m.action == "update"
    result = apply(db, job, m, SALES)
    assert (result["action"], result["revision"]) == ("promote", 2)
    assert rows(db, "select status from events") == [("신규",)]


def test_no_extra_send(db, model):
    job = claim(db, "test")
    model.replies.extend(["bad", "bad"])
    with pytest.raises(RngdError, match="invalid_generation"):
        label_article(model, job)
    assert len(model.sent) == 2
    assert rows(db, "select outcome from model_calls") == [("error",), ("error",)]


def test_single_company_filter(db, model):
    job = claim(db, "One company's quarterly earnings")
    model.replies.append(answer(kind="해설", us=False))
    assert not label_article(model, job).is_event


def test_evaluation_limit(db, model):
    for i in range(21):
        put(db, f"item{i:02d}", -1, {})
    job = claim(db, "US policy announcement")
    model.replies.extend([answer(), {"event": 0, "relation": "신규"}])
    m = match_event(db, model, job, label_article(model, job))
    assert len(m.candidates) <= 5, len(m.candidates)


def test_evaluation_control(db):
    for i in range(6):
        put(db, f"item{i:02d}", -1, {})
    assert len(db.compare_candidates(T, limit=5)) == 5
