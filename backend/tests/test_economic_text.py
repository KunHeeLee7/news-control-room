"""Keep financial notation in plain Korean prose without accepting links or source IDs."""

import unicodedata

import pytest
from fastapi.testclient import TestClient
from match_cases import make_db
from pydantic import ValidationError
from test_db import T, publish
from test_match_jobs import Probe

from app.ask import Draft
from app.db import Database
from app.main import create_app
from app.matches import plain_korean


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app.db import time_of

    monkeypatch.setattr("app.db.time_of", lambda value=None: T if value is None else time_of(value))
    db = Database(tmp_path / "money.db", demo=True)
    db.source("Fed", "official", "https://example.org/feed", 1)
    return db


@pytest.mark.parametrize(
    "title,summary",
    [
        ("미국 달러/원 : 1,420원", "USD/KRW : 1,420, 시각은 09:30:15입니다."),
        ("미국 GDP:3.0%", "발표 금액은 $−12.50이며 영업이익은 −€5입니다."),
        ("미국 금리: 동결", "기준금리 3.5% 유지"),
        ("투자액은 $100입니다.", "이전보다 1.5% 증가했어요."),
        ("미국 CPI: +0.2%", "발표 시각은 08:30, 이전 대비 −0.1%p"),
        ("영업이익: -$1,234.50", "비용은 € 20.09, 매출은 £320입니다."),
        ("환율: 원/달러", "달러당 ₩1,420, 엔화 ¥150.25"),
        ("S&P 500: 0.5% 하락", "매출은 ＄３００, 영업이익은 ￦５００입니다."),
    ],
)
def test_demo_summary_keeps_value_and_source(db, title, summary):
    publish(db, 1, title_ko=title, summary_ko=summary)
    with TestClient(create_app(db)) as client:
        original = client.get("/events/gdp").json()
        reply = client.post("/ask", json={"event_id": "gdp", "question": "내용 요약해줘"})
        assert reply.status_code == 200
        body = reply.json()
        assert body["answer"] == "[예시] " + unicodedata.normalize("NFKC", f"{title} {summary}")
        assert body["source"] == original["updates"][0]
        assert body["event_ids"] == []
        assert client.get("/events/gdp").json() == original


def test_global_answer_keeps_each_amount_and_card_id(db):
    for i, amount in enumerate(["$100", "€200", "₩3,000"], 1):
        publish(db, i, title_ko=f"수출액: {amount}", summary_ko="판매 현황입니다.")
    with TestClient(create_app(db)) as client:
        response = client.post("/ask", json={"question": "수출액"})
        assert response.status_code == 200
        body = response.json()
        assert body["event_ids"] == ["3", "2", "gdp"] and body["source"] is None
        assert body["answer"].count("수출액:") == 3
        assert all(amount in body["answer"] for amount in ("$100", "€200", "₩3,000"))


def test_company_match_and_generated_answer_share_rules(tmp_path):
    db = make_db(tmp_path)
    reason = "수출 계약: $12,500.75 규모입니다."
    unknown = "환율: €1 기준 금액은 미정입니다."
    Probe(db, reason_ko=reason, unknown_ko=unknown).run()
    question = {"event_id": "rule", "ticker": "CHIP", "question": "어떤 관련이 있어?"}
    with TestClient(create_app(db)) as client:
        items = client.get("/briefings?tickers=CHIP").json()["items"]
        assert len(items) == 1
        match = items[0]["matches"][0]
        assert (match["reason_ko"], match["unknown_ko"]) == (reason, unknown)
        body = client.post("/ask", json=question).json()
        assert body["answer"] == f"[예시] {reason} {unknown}"
        assert body["evidence"] == match["evidence"]

    def generate(data):
        return {"answer": reason, "citations": (1, 2)}

    with TestClient(create_app(db, answerer=generate)) as client:
        reply = client.post("/ask", json=question)
        assert reply.status_code == 200
        assert reply.json()["answer"] == "[예시] " + reason
        assert reply.json()["evidence"] == match["evidence"]


@pytest.mark.parametrize(
    "value",
    [
        "참고: https://example.org",
        "참고: example.org",
        "참고: 127.0.0.1",
        "참고: javascript:alert(1)",
        "참고 ＪＡＶＡＳＣＲＩＰＴ： alert(1)",
        "링크: data:text",
        "연락처: tel:12345",
        "자료: file:secret",
        "자료: custom-GDP:payload",
        "자료: GDP:payload",
        "자료: ＨＴＴＰＳ：／／example.org",
        "발표: $100, 참고 example.org",
        "자료: $1,200 및 Ｐａｒｔ ＩＤ １２３",
        "링크: custom:payload",
        "문단: risk-151",
        "공시: nvda-fy23",
        "기사 Article ID: 999",
        "공시 part-id：123",
        "출처: <a>링크</a>",
        "참고: [출처](가짜)",
        "경로: //가짜",
        "매출: $변수",
        "매출: $100\n자료",
        "업종: &lt;b&gt;",
        "업종: A&amp;B",
        "업종: A&#38;B",
        "검색: 가&나=다",
        "업종: A&&B",
        "&업종",
        "업종&",
    ],
)
def test_symbols_cannot_introduce_markup_or_references(value):
    with pytest.raises(ValueError):
        plain_korean(value)


@pytest.mark.parametrize(
    "name", ["DB&I", "AT&T", "R&D", "S&P 500", "Johnson & Johnson", "연구&개발", "Ｒ＆Ｄ"]
)
def test_company_answer_keeps_names_with_an_ampersand(tmp_path, name):
    """Issue 3. A filing's own wording such as DB&I made the whole answer fail with 503."""
    db = make_db(tmp_path)
    Probe(db).run()
    answer = f"공시에서 {name}(이)라는 표현을 확인했습니다."

    def generate(data):
        return {"answer": answer, "citations": (1, 2)}

    with TestClient(create_app(db, answerer=generate)) as client:
        question = {"event_id": "rule", "ticker": "CHIP", "question": "어떤 관련이 있어?"}
        reply = client.post("/ask", json=question)
        assert reply.status_code == 200
        assert unicodedata.normalize("NFKC", answer) in reply.json()["answer"]


def test_rejected_output_never_echoes_provider_text(db):
    publish(db, 1)
    invalid = "수익: $90, 문단: risk-151"

    def generate(data):
        return {"answer": invalid, "citations": (1,)}

    with TestClient(create_app(db, answerer=generate)) as client:
        response = client.post("/ask", json={"event_id": "gdp", "question": "내용 요약"})
        assert response.status_code == 503
        assert set(response.json()) == {"detail"} and "risk-151" not in response.text


def test_answer_length_limit_survives_currency_validation():
    value = "금액: $100".ljust(1600, "원")
    assert Draft(answer=value, citations=(1,)).answer == value
    with pytest.raises(ValidationError):
        Draft(answer=value + "원", citations=(1,))
