"""Questions about a company itself: which news and filings may be used and cited."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import make_db, publish
from test_ask import reply
from test_briefings import save_result
from test_passages import LONG, retriever

from app.ask import FIRM_LATEST, FIRM_NEWS, NO_FIRM, NO_IMPACT, POLICY, Draft
from app.main import create_app
from app.passages import Card
from app.rngd import RngdError
from app.rngd_answer import prompt

ASK = {"ticker": "CHIP", "question": "요즘 어때?"}


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


def says(answer="확인한 내용입니다.", cite=(1,)):
    return Mock(return_value=Draft(answer=answer, citations=cite))


def add_news(db, count):
    for n in range(2, count + 2):
        publish(db, n, event_id=f"e{n}", when=f"2023-10-{17 + n}T14:00:00Z")
        save_result(db, (f"e{n}", 1, "chip"), relation="direct")


def test_answers_from_news_and_filings_and_returns_only_cited(db):
    save_result(db, relation="direct")
    add_news(db, 2)
    provider = says(cite=(1, 4))
    with TestClient(create_app(db, answerer=provider)) as client:
        got = reply(client, ASK)
        assert got["answer_status"] == "answered" and got["event_ids"] == ["e3"]
        assert [e["kind"] for e in got["extra_evidence"]] == ["filing"]
        data = provider.call_args.args[0]
        assert data.kinds == ("event",) * 3 + ("filing",)
        assert list(data.published_on[:3]) == sorted(data.published_on[:3], reverse=True)
        assert '"kind": "filing"' in prompt(data) and '"today"' in prompt(data)
        turn = {"question": ASK["question"], "answer": got["answer"]}
        reply(client, ASK | {"question": "그럼 위험은?", "history": [turn]})
        assert len(provider.call_args.args[0].history) == 1


def test_only_verified_related_news_is_used(db):
    save_result(db, relation="unrelated", parts=())
    provider = says()
    with TestClient(create_app(db, answerer=provider)) as client:
        got = reply(client, ASK)
        assert got["answer_status"] == "insufficient_evidence" and NO_FIRM in got["answer"]
        assert not provider.called
        assert reply(client, ASK | {"ticker": "NOPE"}, 422)


def test_trade_question_never_reaches_the_model(db):
    save_result(db)
    provider, find = says(), Mock()
    with TestClient(create_app(db, answerer=provider, retriever=find)) as client:
        assert reply(client, ASK | {"question": "지금 사도 돼?"})["answer"].endswith(POLICY)
        assert not provider.called and not find.firm.called


def test_limit_keeps_the_latest_and_the_closest(db):
    save_result(db, relation="direct")  # The oldest, and the closest to the question.
    add_news(db, FIRM_NEWS + 2)
    find = retriever()
    order = ("rule", *(f"e{n}" for n in range(2, FIRM_NEWS + 4)))
    from app.passages import FirmFound

    find.firm = Mock(return_value=FirmFound(order))
    provider = says()
    with TestClient(create_app(db, answerer=provider, retriever=find)) as client:
        reply(client, ASK)
        days = provider.call_args.args[0].published_on[:FIRM_NEWS]
        assert "2023-10-17" in days and len(set(days)) == FIRM_NEWS
        assert days[0] == f"2023-10-{17 + FIRM_NEWS + 3}" and FIRM_LATEST < FIRM_NEWS


def test_indirect_news_never_becomes_an_actual_impact(db):
    save_result(db, relation="indirect")
    claim = "이번 조치로 회사 매출이 감소했습니다."
    with TestClient(create_app(db, answerer=says(claim))) as client:
        got = reply(client, ASK)
        assert NO_IMPACT in got["answer"] and got["event_ids"] == []
    with TestClient(create_app(db, answerer=says(claim, (2,)))) as client:
        assert reply(client, ASK)["answer_status"] == "answered"  # A filing may report it.


def test_news_changed_while_answering_is_dropped(db):
    save_result(db, relation="direct")

    def change(data):
        with db.transaction(True) as c:
            c.execute("UPDATE event_companies SET reason_ko='다른 이유'")
        return Draft(answer="확인한 내용입니다.", citations=(1,))

    with TestClient(create_app(db, answerer=change)) as client:
        assert reply(client, ASK)["answer_status"] == "insufficient_evidence"


def test_model_error_in_search_is_reported(db):
    save_result(db)
    find = Mock()
    find.firm.side_effect = RngdError("quota_exhausted")
    with TestClient(create_app(db, answerer=says(), retriever=find)) as client:
        assert "한도" in reply(client, ASK, 503)["detail"]


def test_ranking_reads_the_closest_article_and_reuses_vectors(db):
    with db.transaction(True) as c:
        c.execute("UPDATE articles SET body_text=?", (LONG,))
    cards = [Card("a", 1, "wheat news"), Card("b", 1, "copper news"), Card("c", 1, "ports news")]
    find = retriever()
    found = find.firm(db, "copper?", cards, company_id="chip", at="2026-12-28T00:00:00Z")
    assert found.order[0] == "b" and len(found.news) == 2
    assert any("copper" in part for part in found.news["b"])
    calls = find.embed_batch.call_count
    find.firm(db, "copper?", cards, company_id="chip", at="2026-12-28T00:00:00Z")
    assert find.embed_batch.call_count == calls + 1  # Only the new question.


def test_company_without_news_still_answers_from_filings(db):
    from app.company_knowledge import load_version
    from app.passages import FirmFound

    parts = load_version(db, 1, company_id="chip", document_id="report")
    find = Mock()
    find.firm.return_value = FirmFound(filings=parts)
    with TestClient(create_app(db, answerer=says(), retriever=find)) as client:
        got = reply(client, ASK)
        assert got["answer_status"] == "answered" and got["event_ids"] == []
        assert len(got["extra_evidence"]) == 1
