"""Questions to the whole news chat: a named company, a period, and importance."""

from datetime import date
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import make_db
from test_ask import reply
from test_briefings import save_result
from test_firm import add_news

from app.ask import (
    FIRM_NEWS,
    NO_FIRM_ANSWER,
    NO_IMPACT,
    NO_NEWS_ANSWER,
    UNAVAILABLE,
    AnswerUnavailable,
    Draft,
    General,
    _choose,
    _firm_cards,
)
from app.main import create_app
from app.mentions import ABILITY, companies, period
from app.passages import FirmFound
from app.rngd_answer import general_prompt, prompt

ROWS = [
    {"ticker": "AAPL", "name_ko": "애플", "name_en": "Apple"},
    {"ticker": "AMZN", "name_ko": "아마존", "name_en": "Amazon"},
    {"ticker": "GOOGL", "name_ko": "알파벳", "name_en": "Alphabet"},
    {"ticker": "META", "name_ko": "메타", "name_en": "Meta Platforms"},
    {"ticker": "AMD", "name_ko": "AMD", "name_en": "Advanced Micro Devices"},
]
TODAY = date(2026, 12, 29)  # A Tuesday.


@pytest.mark.parametrize(
    "text,expected",
    [
        ("애플", "AAPL"),
        ("애플은 어떤 회사야?", "AAPL"),
        ("apple news", "AAPL"),
        ("aapl", "AAPL"),
        ("구글이랑 페이스북 비교해줘", "GOOGL META"),
        ("AMD랑 애플", "AAPL AMD"),
        ("애플리케이션이 뭐야?", ""),
        ("파인애플 관세", ""),
        ("메타버스가 뭐야?", ""),
        ("아마존 열대우림", ""),
        ("아마존 강 가뭄", ""),
        ("아마존 강세 이유", "AMZN"),
        ("알파벳 순으로", ""),
        ("알파벳 순이익 얼마야?", "GOOGL"),
        ("메타데이터가 뭐야?", ""),
        ("메타데이터센터", "META"),
        ("pineapple", ""),
        ("삼성전자", ""),
    ],
)
def test_company_names(text, expected):
    assert " ".join(row["ticker"] for row in companies(text, ROWS)) == expected


@pytest.mark.parametrize(
    "text,start,end",
    [
        ("오늘 뉴스", "2026-12-29", "2026-12-29"),
        ("어제 뭐 있었어?", "2026-12-28", "2026-12-28"),
        ("이번 주 소식", "2026-12-28", "2026-12-29"),
        ("지난주 소식", "2026-12-21", "2026-12-27"),
        ("지난달 소식 알려줘", "2026-11-01", "2026-11-30"),
        ("이번달 소식", "2026-12-01", "2026-12-29"),
        ("10월에 무슨 일 있었어?", "2026-10-01", "2026-10-31"),
        ("12월 9일에 무슨 일", "2026-12-09", "2026-12-09"),
        ("12월 9일 이후 소식", "2026-12-09", "2026-12-29"),
        ("12월 31일 소식", "2025-12-31", "2025-12-31"),
        ("2025년 12월 소식", "2025-12-01", "2025-12-31"),
        ("작년 12월 소식", "2025-12-01", "2025-12-31"),
        ("지난해 10월", "2025-10-01", "2025-10-31"),
        ("올해 3월 9일", "2026-03-09", "2026-03-09"),
        ("11월 전기차 판매", "2026-11-01", "2026-11-30"),
        ("12월 전체 소식", "2026-12-01", "2026-12-29"),
        ("10월부터 11월까지 소식", "2026-10-01", "2026-11-30"),
        ("12월 9일부터 15일까지", "2026-12-09", "2026-12-15"),
        ("12월 1일~5일 뉴스", "2026-12-01", "2026-12-05"),
        ("작년 11월부터 1월까지", "2025-11-01", "2026-01-31"),
        ("25년 11월 소식", "2025-11-01", "2025-11-30"),
        ("25년 11월부터 12월까지", "2025-11-01", "2025-12-31"),
        ("11월보다 12월 고용이 늘었어?", "2026-11-01", "2026-12-29"),
        ("작년 11월이랑 12월 비교", "2025-11-01", "2025-12-31"),
        ("12월 24일, 25일 소식", "2026-12-24", "2026-12-25"),
        ("12월 24일, 30일 유예", "2026-12-24", "2026-12-24"),
    ],
)
def test_periods(text, start, end):
    span = period(text, TODAY)
    assert (str(span.start), str(span.end)) == (start, end)


@pytest.mark.parametrize(
    "text",
    [
        "관세가 뭐야?",
        "3개월 동안",
        "2027년 1월 시행",
        "내년 1월",
        "12월 9일 전에",
        "12월 9일까지",
        "2월 30일",
        "오늘날 경제",
        "13월",
        "9999년 12월",
        "작년 3월이랑 올해 12월 비교",
    ],
)
def test_no_period(text):
    assert period(text, TODAY) is None


def test_range_guesses_the_last_winter_before_a_leap_year():
    span = period("10월부터 2월까지 금리 소식", date(2027, 1, 3))
    assert (span.start, span.end) == (date(2026, 10, 1), date(2027, 1, 3))


def test_period_accepts_the_korean_and_the_original_day():
    released = "2026-12-09T19:00:00.000000Z"  # 04:00 on the 10th in Korea.
    assert period("12월 9일", TODAY).holds(released) and period("12월 10일", TODAY).holds(released)
    assert not period("12월 11일", TODAY).holds(released)


def test_chosen_news_follow_the_period_and_the_importance():
    shelf = {f"d{n}": (3, f"2026-12-{n:02}T12:00:00Z") for n in range(28, 0, -1)}
    shelf |= {f"o{n}": (3, f"2026-10-{n:02}T12:00:00Z") for n in range(12, 0, -1)}
    shelf["d5"] = 5, shelf["d5"][1]
    shelf["o2"] = 5, shelf["o2"][1]
    order = ("d3", *(i for i in shelf if i != "d3"))
    october = _choose(shelf, order, period("10월 소식", TODAY), False)
    assert october[0] == "o2" and len(october) == FIRM_NEWS
    assert sum(i.startswith("o") for i in october) == FIRM_NEWS - 2 and "d3" in october
    assert _choose(shelf, order, None, True)[0] == "d5"
    assert _choose(shelf, order, None, False)[:4] == ("d28", "d27", "d26", "d25")
    assert _choose(shelf, order, period("8월 소식", TODAY), False)[0] == "d28"


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


def finder():
    find = Mock()
    find.firm.return_value = FirmFound(("rule",))
    return find


def client(db, answers, general=None):
    """answers sees the input and returns a draft or None."""
    talk = general or Mock(return_value=General(kind="search", answer=None))
    return TestClient(create_app(db, answerer=answers, retriever=finder(), general=talk))


def firm_only(text="공시에서 확인한 내용입니다.", cite=(1,)):
    return Mock(side_effect=lambda data: Draft(answer=text, citations=cite) if data.ticker else None)


def name(db):
    with db.transaction() as c:
        return c.execute("SELECT name_ko FROM companies WHERE ticker='CHIP'").fetchone()[0]


def test_named_company_is_answered_from_its_news_and_filings(db):
    save_result(db, relation="direct")
    answers = firm_only(cite=(1, 2))
    with client(db, answers) as api:
        got = reply(api, {"question": f"{name(db)} 어때?"})
        assert got["basis"] == "sources" and got["event_ids"] == ["rule"]
        assert [e["kind"] for e in got["extra_evidence"]] == ["filing"]
        assert answers.call_count == 1  # The company comes first, so the news is not asked too.


def test_news_answers_when_the_company_has_nothing(db):
    save_result(db, relation="direct")
    answers = Mock(
        side_effect=lambda data: None if data.ticker else Draft(answer="소식입니다.", citations=(1,))
    )
    with client(db, answers) as api:
        got = reply(api, {"question": "CHIP 소식"})
        assert got["answer"].endswith("소식입니다.") and got["extra_evidence"] == []
        assert [call.args[0].ticker for call in answers.call_args_list] == ["CHIP", None]


def test_follow_up_keeps_the_company_until_the_topic_moves(db):
    save_result(db, relation="direct")
    answers = firm_only()
    general = Mock(return_value=General(kind="general", answer="국내총생산이에요."))
    with client(db, answers, general) as api:
        first = reply(api, {"question": "CHIP"})
        turns = [{"question": "CHIP", "answer": first["answer"]}]
        got = reply(api, {"question": "경쟁사는?", "history": turns})
        assert got["basis"] == "sources" and answers.call_args.args[0].ticker == "CHIP"
        answers.reset_mock()
        reply(api, {"question": "그 회사 위험은?", "history": turns})
        assert [call.args[0].ticker for call in answers.call_args_list] == ["CHIP"]

        answers.side_effect = lambda data: None
        aside = reply(api, {"question": "GDP가 뭐야?", "history": turns})
        turns += [{"question": "GDP가 뭐야?", "answer": aside["answer"]}]
        answers.reset_mock()
        reply(api, {"question": "예를 들어줘", "history": turns})
        assert [call.args[0].ticker for call in answers.call_args_list] == [None]


def test_refused_company_answer_never_returns_another_way(db):
    save_result(db, relation="indirect")
    answers = firm_only("이번 조치로 회사 매출이 감소했습니다.")
    general = Mock()
    with client(db, answers, general) as api:
        got = reply(api, {"question": "CHIP 영향은?"})
        assert got["basis"] == "none" and got["event_ids"] == [] == got["extra_evidence"]
        assert NO_IMPACT in got["answer"] or NO_FIRM_ANSWER in got["answer"]
        assert answers.call_count == 1 and not general.called


def test_held_message_fits_the_question(db):
    save_result(db, relation="direct")
    with client(db, Mock(return_value=None)) as api:
        assert NO_FIRM_ANSWER in reply(api, {"question": "CHIP 직원 수는?"})["answer"]
        assert NO_NEWS_ANSWER in reply(api, {"question": "삼성전자"})["answer"]


def test_model_sees_importance_period_and_covered_companies(db):
    save_result(db, relation="direct")
    add_news(db, 2)
    answers = Mock(return_value=None)
    general = Mock(return_value=General(kind="search", answer=None))
    with client(db, answers, general) as api:
        reply(api, {"question": "2023년 10월에 무슨 일 있었어?"})
        data = answers.call_args.args[0]
        assert data.period[1:] == ("2023-10-01", "2023-10-31", True)
        assert len(data.importance) == len(data.facts)
        assert '"importance"' in prompt(data) and '"period"' in prompt(data)
        assert name(db) in general.call_args.args[0].covered
        assert name(db) in general_prompt(general.call_args.args[0])
        reply(api, {"question": "2022년 3월 소식"})
        assert answers.call_args.args[0].period[3] is False
        assert "모아둔 것에 없습니다" in prompt(answers.call_args.args[0])


@pytest.mark.parametrize("state", ["held", "pending"])
def test_own_news_is_read_while_its_judgement_waits(db, state):
    with db.transaction(True) as c:
        c.execute("UPDATE events SET title_ko='CHIP 실적 발표'")
        c.execute("UPDATE event_companies SET state=? WHERE company_id='chip'", (state,))
    answers = firm_only()
    with client(db, answers) as api:
        got = reply(api, {"question": "CHIP 소식"})
        data = answers.call_args.args[0]
        assert data.links[0][0] == "direct" and data.facts[0].title == "CHIP 실적 발표"
        assert got["event_ids"] == ["rule"]


def test_unrelated_judgement_still_wins_over_the_title(db):
    save_result(db, relation="unrelated", parts=())
    with db.transaction(True) as c:
        c.execute("UPDATE events SET title_ko='CHIP 실적 발표'")
    answers = Mock(return_value=None)
    with client(db, answers) as api:
        reply(api, {"question": "CHIP 소식"})
        assert all(call.args[0].ticker is None for call in answers.call_args_list)


def test_business_follow_up_asks_the_company_first(db):
    save_result(db, relation="direct")
    answers = Mock(return_value=Draft(answer="확인한 내용입니다.", citations=(1,)))
    with client(db, answers) as api:
        first = reply(api, {"question": "CHIP"})
        turns = [{"question": "CHIP", "answer": first["answer"]}]
        answers.reset_mock()
        reply(api, {"question": "무슨 사업 해?", "history": turns})
        assert [call.args[0].ticker for call in answers.call_args_list] == ["CHIP"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("그럼 어떤 기업 볼 수 있어?", True),
        ("어떤 회사 다뤄?", True),
        ("넌 뭘 할 수 있어?", True),
        ("이 서비스는 뭐 하는 거야?", True),
        ("도와줄 수 있는 게 뭐야?", True),
        ("어떤 기업이 관세 영향을 받아?", False),
        ("어떤 기업이 지원금을 받았어?", False),
        ("어떤 기업을 지원하는 정책이 나왔어?", False),
        ("어느 회사를 다루는 소식이야?", False),
        ("뭐 하는 곳이야?", False),
        ("베트남 협정이랑 관련 있는 기업 있어?", False),
    ],
)
def test_ability_questions(db, text, expected):
    assert bool(ABILITY.search(text)) is expected
    if expected:
        answers = Mock()
        with client(db, answers) as api:
            got = reply(api, {"question": text})
            assert name(db) in got["answer"] and got["basis"] == "chat" and not answers.called


def test_ordinal_follow_up_keeps_the_asked_days(db):
    save_result(db, relation="direct")
    answers = Mock(return_value=Draft(answer="확인한 내용입니다.", citations=(1,)))
    with client(db, answers) as api:
        question = "2023년 10월 소식"
        turns = [{"question": question, "answer": reply(api, {"question": question})["answer"]}]
        reply(api, {"question": "첫 번째 거 더 알려줘", "history": turns})
        assert answers.call_args.args[0].period[1] == "2023-10-01"
        reply(api, {"question": "관세는?", "history": turns})
        assert answers.call_args.args[0].period is None


def test_named_company_keeps_the_asked_period(db):
    save_result(db, relation="direct")
    add_news(db, 10)  # The first one, from October 17, is far from the newest four.
    answers = firm_only()
    with client(db, answers) as api:
        reply(api, {"question": "CHIP 2023년 10월 17일 소식"})
        data = answers.call_args.args[0]
        assert "2023-10-17" in data.published_on and data.period[3] is True
        assert '"period"' in prompt(data) and "질문한 기간은 period입니다" in prompt(data)
        reply(api, {"question": "CHIP 2022년 3월 소식"})
        assert answers.call_args.args[0].period[3] is False
        reply(api, {"question": "CHIP 중요한 소식"})
        assert answers.call_args.args[0].importance and '"importance"' in prompt(
            answers.call_args.args[0]
        )


@pytest.mark.parametrize(
    "question",
    ["경기 침체 위험이 커졌어?", "미국 공장 고용은 어때?", "관세 정책이 기업에 어떤 영향을 줘?"],
)
def test_question_with_its_own_subject_searches_all_news(db, question):
    save_result(db, relation="direct")
    answers = Mock(return_value=Draft(answer="확인한 내용입니다.", citations=(1,)))
    with client(db, answers) as api:
        turns = [{"question": "CHIP", "answer": reply(api, {"question": "CHIP"})["answer"]}]
        answers.reset_mock()
        reply(api, {"question": question, "history": turns})
        assert [call.args[0].ticker for call in answers.call_args_list] == [None]
        answers.reset_mock(return_value=True)
        answers.return_value = None  # Nor does the company step in when the news has no answer.
        reply(api, {"question": question, "history": turns})
        assert [call.args[0].ticker for call in answers.call_args_list] == [None]


def test_guessed_company_never_blocks_general_knowledge(db):
    save_result(db, relation="direct")
    first = firm_only()
    general = Mock(return_value=General(kind="general", answer="설명이에요."))
    with client(db, first, general) as api:
        turns = [{"question": "CHIP", "answer": reply(api, {"question": "CHIP"})["answer"]}]
        first.side_effect = lambda data: (
            Draft(answer="잘못된 번호", citations=(99,)) if data.ticker else None
        )
        assert reply(api, {"question": "그럼 왜 그래?", "history": turns})["basis"] == "general"
        first.reset_mock()
        assert reply(api, {"question": "환율이 뭐야?", "history": turns})["basis"] == "general"
        assert [call.args[0].ticker for call in first.call_args_list] == [None]


def test_unreadable_filing_leaves_the_news(db, monkeypatch):
    save_result(db, relation="direct")
    answers = Mock(return_value=Draft(answer="소식입니다.", citations=(1,)))

    def broken(*args):
        raise AnswerUnavailable(UNAVAILABLE)

    monkeypatch.setattr("app.ask._company", broken)
    with client(db, answers) as api:
        assert reply(api, {"question": "CHIP 소식"})["event_ids"] == ["rule"]


def test_older_company_news_survives_a_busy_week(db, monkeypatch):
    save_result(db, relation="direct")  # From October 17, outside the newest three.
    add_news(db, 4)
    monkeypatch.setattr("app.ask.FIRM_SCAN", 3)
    monkeypatch.setattr("app.ask._firm_cards", _every_card)
    answers = firm_only()
    with client(db, answers) as api:
        assert reply(api, {"question": "CHIP 중요한 소식"})["basis"] == "sources"
        reply(api, {"question": "CHIP 2023년 10월 17일 소식"})
        data = answers.call_args.args[0]
        assert data.period[3] is True and "2023-10-17" in data.published_on
        answers.side_effect = lambda data: None
        reply(api, {"question": "2023년 10월 17일 소식"})
        data = answers.call_args.args[0]
        assert data.ticker is None and data.period[3] is True and "2023-10-17" in data.published_on


def _every_card(db, ticker, load=_firm_cards):
    """The company list has its own limit, so it still holds what the whole list left out."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.ask.FIRM_SCAN", 200)
        return load(db, ticker)


def test_failed_judgement_never_ends_the_company_search(db):
    save_result(db, relation="direct")
    add_news(db, 1)
    with db.transaction(True) as c:
        c.execute("UPDATE events SET title_ko='CHIP 실적 발표' WHERE id='e2'")
        c.execute("UPDATE event_companies SET state='failed',relation=NULL WHERE event_id='e2'")
    answers = firm_only()
    with client(db, answers) as api:
        for question in ("CHIP 소식", "CHIP 중요한 소식", "CHIP 2023년 10월 소식"):
            assert reply(api, {"question": question})["basis"] == "sources", question
            assert "CHIP 실적 발표" in [fact.title for fact in answers.call_args.args[0].facts]
