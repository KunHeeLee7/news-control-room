"""Answers written word by word. Nothing unverified may reach the reader."""

import json
import sqlite3
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from match_cases import make_db
from test_ask import BODY, save_result

from app.ask import AnswerUnavailable, Draft, QuestionService
from app.main import create_app
from app.passages import Found
from app.rngd import RngdClient, RngdError, RngdSettings
from app.rngd_answer import written

EVENT = {"event_id": "rule", "question": "무슨 발표야?"}


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


def writer(text, citations=(1,)):
    """An answerer that writes one character at a time."""

    def answer(data):
        for i in range(1, len(text) + 1):
            if data.on_text:
                data.on_text(text[:i])
        return Draft(answer=text, citations=citations)

    return answer


def ask(client, body):
    response = client.post("/ask/stream", json=body)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    rows = [json.loads(line) for line in response.text.splitlines()]
    assert all(set(row) == {"text"} for row in rows[:-1])
    return [row["text"] for row in rows[:-1]], rows[-1]


def test_text_grows_and_ends_with_the_ask_result(db):
    text = "미국이 반도체 수출 통제 기준을 바꾸고 새로운 허가 절차를 함께 발표했어요."
    with TestClient(create_app(db, answerer=writer(text))) as client:
        seen, last = ask(client, EVENT)
        assert len(seen) >= 4 and all(text.startswith(s) for s in seen)
        assert seen == sorted(set(seen), key=len) and seen[-1] != text
        assert last["status"] == 200 and last["history_reset"] is False
        assert last["result"] == client.post("/ask", json=EVENT).json()


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        (
            "미국이 새 기준을 오늘 발표하면서 지원금으로 모두 5억 달러를 약속했다고 자료에서 밝혔어요.",
            "5억",
        ),
        ("백악관은 지원 규모가 3억 5천만에서 7억 2천 3백만 미국 달러라고 자료에서 밝혔어요.", "3억"),
        ("미국이 새 기준을 오늘 발표했으니 지금 바로 이 주식을 매수하세요 라고 말할 수 있어요.", "매수"),
    ],
)
def test_wrong_amount_or_advice_is_never_shown(db, text, hidden):
    app = create_app(db, answerer=writer(text), retriever=Mock(return_value=Found()))
    with TestClient(app) as client:
        seen, last = ask(client, EVENT)
        assert seen and not any(hidden in s for s in seen)
        assert last["result"]["source"] is None and hidden not in last["result"]["answer"]


def test_company_answer_streams_and_can_be_withheld(db):
    save_result(db)
    text = "미국이 바꾼 수출 통제 기준은 이 회사가 파는 반도체 제품에 닿아 있어요."
    with TestClient(create_app(db, answerer=writer(text))) as client:
        seen, last = ask(client, BODY)
        assert seen and last["result"]["used_sources"] == ["event"]
    # Bad citation numbers are known only at the end. The last line still withholds the answer.
    with TestClient(create_app(db, answerer=writer(text, (9,)))) as client:
        _, last = ask(client, BODY)
        assert last["result"]["answer_status"] == "insufficient_evidence"


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (AnswerUnavailable("잠시 후"), 503),
        (sqlite3.OperationalError("secret"), 503),
        (KeyError("secret"), 500),
    ],
)
def test_failure_is_the_last_line(db, monkeypatch, error, status):
    monkeypatch.setattr(QuestionService, "answer", Mock(side_effect=error))
    with TestClient(create_app(db, answerer=writer("답"))) as client:
        seen, last = ask(client, EVENT)
        assert seen == [] and last["status"] == status and "secret" not in str(last)


def test_unknown_event_ticker_and_bad_form(db):
    with TestClient(create_app(db, answerer=writer("답"))) as client:
        assert ask(client, EVENT | {"event_id": "none"})[1]["status"] == 404
        assert ask(client, BODY | {"ticker": "NOPE"})[1]["status"] == 422
        bad = client.post("/ask/stream", json={"question": "", "secret": "private"})
        assert bad.status_code == 422 and "private" not in bad.text


def client_for(db, handler, retries=0):
    cfg = RngdSettings(
        "https://rngd.test/v1", "private-test-key", "gemma", "embed", 3, 5, max_retries=retries
    )
    return RngdClient(cfg, db=db, transport=httpx.MockTransport(handler))


def sse(*pieces, done=True):
    rows = [{"choices": [{"delta": {"role": "assistant", "content": ""}}]}]
    rows += [{"choices": [{"delta": {"content": p}}]} for p in pieces]
    rows += [{"choices": [{"delta": {}, "finish_reason": "stop"}]}, {"choices": [], "usage": {}}]
    text = "".join(f"data: {json.dumps(r)}\n\n" for r in rows)
    return httpx.Response(200, text=text + ("data: [DONE]\n\n" if done else ""))


def outcomes(db):
    with db.transaction() as c:
        return [r[0] for r in c.execute("SELECT error_code FROM model_calls ORDER BY id")]


def test_client_reads_pieces_and_records_one_call(db):
    def respond(request):
        assert json.loads(request.content)["stream"] is True
        return sse("한", "국어")

    seen = []
    assert client_for(db, respond).generate_stream("질문", seen.append) == "한국어"
    assert seen == ["한", "한국어"] and outcomes(db) == [None]


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (lambda: sse("반쪽", done=False), "connection_error"),
        (lambda: sse(), "invalid_generation"),
        (lambda: sse("private-", "test-key"), "invalid_generation"),
        (lambda: sse("가" * 20001), "invalid_generation"),
        (lambda: httpx.Response(200, text="data: {bad\n\n"), "invalid_generation"),
        (lambda: httpx.Response(200, text='data: {"error":{"code":503}}\n\n'), "http_error"),
        (lambda: httpx.Response(429), "http_error"),
        (lambda: httpx.Response(503, headers={"retry-after": "9"}), "retry_deferred"),
    ],
)
def test_client_failure_is_safe(db, reply, code):
    seen = []
    with pytest.raises(RngdError) as caught:
        client_for(db, lambda request: reply()).generate_stream("질문", seen.append)
    assert caught.value.code == code and "private-test-key" not in "".join(seen)


def test_slow_stream_stops_at_the_limit(db, monkeypatch):
    clock = iter(range(0, 1000, 2))
    monkeypatch.setattr("app.rngd.monotonic", lambda: next(clock))
    with pytest.raises(RngdError) as caught:
        client_for(db, lambda request: sse(*"가나다라마바사")).generate_stream("질문", lambda text: None)
    assert caught.value.code == "timeout"


def test_unfinished_json():
    raw = json.dumps({"answer": '그는 "허가"라고\n말했어요 \U0001f600', "citations": [1]})
    texts = [written(raw[:i]) for i in range(len(raw) + 1)]
    assert texts[-1] == json.loads(raw)["answer"]
    assert all(texts[-1].startswith(t) for t in texts)
    assert written('{"answer":null,"citations":[]}') == ""
