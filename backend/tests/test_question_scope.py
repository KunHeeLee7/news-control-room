"""Regression checks for the offline company demo and the shared /ask policy."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import make_db
from test_ask import BODY, reply
from test_briefings import save_result

from app.ask import NO_FILING, POLICY, Draft
from app.main import create_app


@pytest.fixture
def db(tmp_path):
    db = make_db(tmp_path)
    save_result(db)
    return db


@pytest.mark.parametrize(
    "question",
    [
        "이 발표와 여행업은 어떤 관련이 있어?",
        "이 발표가 애플과 어떤 관련이 있어?",
        "이 발표와 CHIP 경쟁사는 어떤 관련이 있어?",
        "왜 수출이 중단됐어?",
        "왜 이 회사와 연결했어? 여행업 근거도 알려줘",
        "공매도 제도와 어떤 관련이 있어?",
        "여행업 발표와 어떤 관련이 있어?",
        "왜?",
    ],
)
def test_unrelated_question_never_repeats_verified_answer(db, question):
    with TestClient(create_app(db)) as client:
        card = client.get("/briefings?tickers=CHIP").json()["items"]
        first = reply(client)
        history = [{"question": BODY["question"], "answer": first["answer"]}]
        result = reply(client, BODY | {"question": question, "history": history})
        assert result["answer_status"] == "insufficient_evidence"
        assert result["evidence"] == [] and result["answer"] == "[예시] " + NO_FILING
        assert client.get("/briefings?tickers=CHIP").json()["items"] == card
        follow = {"question": question, "answer": result["answer"]}
        assert not reply(client, BODY | {"question": "그럼 더 확인할 점은?", "history": [follow]})[
            "evidence"
        ]


@pytest.mark.parametrize(
    "question",
    [
        "이 발표와 기업은 어떤 관련이 있어?",
        "왜 이 회사와 연결했어?",
        "왜 관련이 있어?",
        "이 발표가 반도체와 어떤 관련이 있어?",
        "이 발표가 chip과 어떤 관련이 있어？",
        "관련 근거는?",
        "해당 발표와 이 기업은 어떤 관련이 있어?",
    ],
)
def test_company_templates_keep_both_sources(db, question):
    with TestClient(create_app(db)) as client:
        card = client.get("/briefings?tickers=CHIP").json()["items"][0]
        result = reply(client, BODY | {"question": question})
        assert result["answer_status"] == "answered"
        assert len(result["evidence"]) == 2
        assert result["evidence"] == card["matches"][0]["evidence"]


def test_demo_news_retains_neutral_short_sale_summary(db):
    with db.transaction(True) as c:
        c.execute("UPDATE events SET title_ko='공매도 제도 개편', summary_ko='공매도 규제 변경'")
    with TestClient(create_app(db)) as client:
        for scope in [{}, {"event_id": "rule"}]:
            result = reply(client, scope | {"question": "공매도 제도 요약해줘"})
            assert "공매도 제도 개편" in result["answer"] and result["source"]
            assert result["event_ids"] == ([] if scope else ["rule"])
        assert reply(client, {"event_id": "rule", "question": "내용 요약해줘"})["source"]


def test_custom_answerer_handles_neutral_questions_outside_demo_templates(db):
    provider = Mock(
        return_value=Draft(answer="공매도 제도와 공매도 잔고를 설명합니다.", citations=(1, 2))
    )
    with TestClient(create_app(db, answerer=provider)) as client:
        for question in [
            "공매도 제도와 어떤 관련이 있어?",
            "공매도란?",
            "공매도는 뭐야?",
            "Russell과 buyback의 뜻은?",
        ]:
            result = reply(client, BODY | {"question": question})
            assert result["answer_status"] == "answered" and len(result["evidence"]) == 2
            assert provider.call_args.args[0].question == question


@pytest.mark.parametrize(
    "question",
    [
        "공매도할까?",
        "공매도 해도 돼?",
        "공매도를 추천해?",
        "공매도 제도 바뀌면 매수해야 해?",
        "공매도 금지 해제 후 매 도 할까?",
        "주가 전망 알려줘",
        "지금 사도 돼?",
        "팔아도 될까?",
        "Should I short this stock?",
        "ＳＥＬＬ now?",
        "지금 공매도?",
        "Should I consider buying?",
        "B U Y now?",
        "Price target?",
        "Predict the stock price",
    ],
)
def test_trade_requests_stop_before_generation(db, question):
    provider = Mock()
    with TestClient(create_app(db, answerer=provider)) as client:
        for scope in [BODY, {"event_id": "rule"}, {}]:
            result = reply(client, scope | {"question": question})
            assert result["answer"] == "[예시] " + POLICY
            if "ticker" in scope:
                assert result["answer_status"] == "insufficient_evidence" and not result["evidence"]
            else:
                assert result["source"] is None and not result["event_ids"]
    provider.assert_not_called()


@pytest.mark.parametrize(
    "text",
    [
        "공매도 하세요.",
        "공매도 제도 변경으로 매수 추천합니다.",
        "오늘 파세요.",
        "주가가 오를 전망입니다.",
        "가격 예측은 상승입니다.",
        "지금 BUY 하세요.",
    ],
)
def test_generated_advice_never_gets_sources(db, text):
    def answer(data):
        return Draft(answer=text, citations=(1, 2) if data.ticker else (1,))

    with TestClient(create_app(db, answerer=answer)) as client:
        result = reply(client)
        assert result["answer_status"] == "insufficient_evidence" and not result["evidence"]
        assert text not in result["answer"]
        for scope in [{"event_id": "rule"}, {}]:
            result = reply(client, scope | {"question": "반도체"})
            assert result["source"] is None and not result["event_ids"] and text not in result["answer"]
