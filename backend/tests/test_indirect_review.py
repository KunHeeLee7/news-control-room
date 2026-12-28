"""I5-F2. Same evidence gate for new judgments, historical cards and company Q&A."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import counts, make_db, register
from test_briefings import save_result
from test_quality import check

from app.ask import Draft
from app.demo_matches import CANDIDATE, EVENT, REPLY
from app.indirect import asserts_impact
from app.main import create_app
from app.match_store import read_verified_match, visible_match

WATER = "가뭄으로 남서부 수력 발전량이 감소했다."
FACILITY = "수력 발전량 감소로 데이터센터 AZ-71의 전력 공급이 제한됐다."
EXPOSED = "We operate the AZ-71 data center under a power supply agreement."
WEAK = "Power or water shortages may delay our customers' data center expansion."


def review(headline, filing, news_span, filing_span, **values):
    event = EVENT.model_copy(update={"title_ko": headline, "summary_ko": headline})
    reply = dict(REPLY, link="facility", news_span=news_span, filing_span=filing_span)
    reply.update(values)
    return check(event, replace(CANDIDATE, text=filing), reply)


@pytest.mark.parametrize(
    ("news", "filing", "left", "right"),
    [
        (WATER, WEAK, "수력 발전량", "Power or water shortages"),
        (WATER, "Drought may increase energy costs.", "가뭄으로", "energy costs"),
        (WATER, "We operate data centers in the Southwest.", "남서부", "Southwest"),
        (FACILITY, EXPOSED.replace("AZ-71", "AZ-710"), "데이터센터", "data center"),
        (FACILITY, "We do not operate the AZ-71 data center.", "AZ-71", "AZ-71"),
        (FACILITY, "The AZ-71 data center is a competitor's example.", "AZ-71", "AZ-71"),
        ("가뭄에 발전량 감소. 다른 소식은 AZ-71 시설이다.", EXPOSED, "가뭄에", "AZ-71"),
    ],
)
def test_general_risk_does_not_establish_local_exposure(news, filing, left, right):
    held, codes, _ = review(news, filing, left, right)
    assert codes == ["missing_local_exposure"]
    assert held.state == "held" and held.relation is None and not held.evidence_pairs


@pytest.mark.parametrize(
    ("news", "filing", "key"),
    [
        (FACILITY, EXPOSED, "AZ-71"),
        (
            "가뭄으로 Desert Ridge Data Center의 전력 공급이 제한됐다.",
            "We operate the Desert Ridge Data Center.",
            "Desert Ridge Data Center",
        ),
        (
            "지역 정전으로 공급 계약 PPA-57의 인도가 중단됐다.",
            "We signed power contract PPA-57.",
            "PPA-57",
        ),
    ],
)
def test_specific_power_connection_survives(news, filing, key):
    result, codes, _ = review(
        news, filing, key, key, reason_ko="공시와 뉴스가 같은 공급 대상을 언급합니다."
    )
    assert not codes and result.relation == "indirect" and len(result.evidence_pairs) == 1


@pytest.mark.parametrize("field", ["reason_ko", "unknown_ko"])
def test_shared_facility_does_not_prove_loss(field):
    result, codes, _ = review(
        FACILITY, EXPOSED, "AZ-71", "AZ-71", **{field: "이번 일로 매출이 감소했습니다."}
    )
    assert codes == ["unverified_impact"] and result.state == "held"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("실제 손실이 발생했다.", True),
        ("기업이 타격을 받았습니다.", True),
        ("조업이 중단됐습니다.", True),
        ("피해가 발생했다고 단정할 수 없습니다.", False),
        ("매출이 감소할 위험이 있습니다.", False),
        ("피해 발생 여부는 알 수 없습니다.", False),
    ],
)
def test_limit_language(text, expected):
    assert asserts_impact(text) is expected


@pytest.mark.parametrize(
    ("news", "reason", "code"),
    [
        ("연방공개시장위원회 회의 일정 수정", "금리 인상이 소비자 지출과 연결됩니다.", "meeting_only"),
        ("기준금리 동결 결정", "금리 상승에 따른 소비 감소 위험입니다.", "rate_mismatch"),
        ("기준금리 동결 결정", "금리 인상이 아니라 동결입니다.", None),
        ("기준금리 인상 결정", "금리 인상으로 수요가 줄 수 있습니다.", None),
    ],
)
def test_meeting_and_rate_are_distinct(news, reason, code):
    result, codes, _ = review(
        news, "Interest rates may affect demand.", news, "Interest rates", reason_ko=reason
    )
    assert codes == ([code] if code else [])
    assert result.relation == (None if code else "indirect")


def test_public_read_holds_old_weak_match_without_altering_archive(tmp_path, monkeypatch):
    import match_cases

    monkeypatch.setattr(
        match_cases, "EVENT", EVENT.model_copy(update={"title_ko": WATER, "summary_ko": WATER})
    )
    db = make_db(tmp_path)
    save_result(db)
    register(db, company="other", doc="other_report")
    save_result(db, key=("rule", 1, "other"), relation="direct", doc="other_report")
    before = counts(db)
    generate = Mock(return_value=Draft(answer="피해가 발생했습니다.", citations=(1, 2)))
    with TestClient(create_app(db, answerer=generate)) as client:
        data = client.get("/briefings?tickers=CHIP,OTHER").json()
        assert data["analysis_status"] == "partial"
        assert [m["ticker"] for m in data["items"][0]["matches"]] == ["OTHER"]
        assert client.get("/events/rule").status_code == 200
        for history in ([], [{"question": "처음", "answer": "이전 응답입니다."}]):
            req = {"ticker": "CHIP", "event_id": "rule", "question": "실제 영향은?", "history": history}
            answer = client.post("/ask", json=req).json()
            assert answer["answer_status"] == "insufficient_evidence"
            assert not answer["evidence"] and "해당 지역" in answer["answer"]
        generate.assert_not_called()
        direct = client.post("/ask", json=dict(req, ticker="OTHER", history=[])).json()
        assert direct["answer_status"] == "answered"
    assert counts(db) == before and visible_match(db, "rule", 1, "chip") is None
    with db.transaction() as c:
        row = c.execute("SELECT * FROM event_companies WHERE company_id='chip'").fetchone()
        assert read_verified_match(db, c, row).review_issue == "missing_local_exposure"


def test_two_valid_citations_cannot_turn_an_inference_into_a_loss(tmp_path):
    db = make_db(tmp_path)
    save_result(db)
    generate = Mock(
        side_effect=[
            Draft(answer="실제 피해가 발생했어요.", citations=(1, 2)),
            Draft(answer="실제 피해가 발생했는지는 확인되지 않았습니다.", citations=(1, 2)),
        ]
    )
    with TestClient(create_app(db, answerer=generate)) as client:
        req = {"ticker": "CHIP", "event_id": "rule", "question": "실제 영향은?"}
        first = client.post("/ask", json=req).json()
        assert first["answer_status"] == "insufficient_evidence" and not first["evidence"]
        second = client.post("/ask", json=req).json()
        assert second["answer_status"] == "answered" and len(second["evidence"]) == 2
    assert generate.call_count == 2
