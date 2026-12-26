"""분류 코드의 규칙을 고정 응답으로 확인한다. 모델의 정확도 시험이 아니다."""

import json
import sys
from datetime import timedelta

import httpx
import pytest

from app.classify import Label, _stated, label_article, match_event
from app.db import Database, StaleCandidate, time_of
from app.rngd import RngdClient, RngdError, RngdSettings

T = time_of("2026-11-17T14:00:00Z")
SALES = {"indicator": "소매판매", "period_key": "2026-10"}
CARD = {
    "title_ko": "미국 10월 소매판매 0.2% 증가",
    "summary_ko": "소매판매가 늘었어요.",
    "key_label": "소매판매",
    "key_value": "0.2%",
    "why_ko": "소비",
    "good_ko": "증가",
    "worry_ko": "둔화",
    "importance": 4,
    "importance_reason": "경제 전반",
}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "chromadb", None)
    db = Database(tmp_path / "events.sqlite3")
    db.source("Census", "official", "https://example.org/official", 1)
    db.source("News", "news", "https://example.org/news", 15)
    return db


@pytest.fixture
def model(db):
    """정한 순서대로 답하는 모델. 받은 요청은 sent에 남긴다."""
    replies, sent = [], []

    def handle(request):
        sent.append(json.loads(request.content))
        answer = replies.pop(0)
        content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    settings = RngdSettings("https://rngd.test/v1", "dummy-key", "gen", "emb", 3, 5, max_retries=0)
    client = RngdClient(settings, db=db, transport=httpx.MockTransport(handle))
    client.replies, client.sent = replies, sent
    return client


def claim(db, title, *, news=True, days=0, body="x" * 600):
    when = T + timedelta(days=days)
    row = {
        "title": title,
        "publisher": "News" if news else "Census",
        "url": f"https://example.org/{abs(hash((title, days, news)))}",
        "published_at": when,
        "body": None if news else body,
    }
    db.save_batch(2 if news else 1, [row], now=when)
    return db.claim_next(when)


def apply(db, job, match, topic, name=None):
    decision = {
        "action": match.action,
        "relation": match.relation,
        "target_event_id": match.event_id,
        "card": CARD | topic,
    }
    return db.apply_result(
        job["article_id"],
        job["tries"],
        decision,
        job["published_at"],
        new_id=name,
        candidates=match.candidates,
    )


def add(db, client, title, topic, name, **kwargs):
    job = claim(db, title, **kwargs)
    match = match_event(db, client, job, Label(True, "발표", **topic))
    assert match.action == "create"
    return apply(db, job, match, topic, name)


def answer(topic="없음", period="없음", kind="발표", us=True):
    return {"us_economy": us, "topic": topic, "period": period, "type": kind}


@pytest.mark.parametrize(
    ("period", "text", "at", "expected"),
    [
        ("2026-10", "US retail sales rise in October", "2026-11-17", True),
        ("2026-10", "Retail sales rose last month", "2026-11-17", True),
        ("2026-12", "Prices rose last month", "2027-01-13", True),
        ("2026-10", "미국 10월 고용", "2026-11-06", True),
        ("2026-Q3", "GDP (Advance Estimate), 3rd Quarter 2026", "2026-10-29", True),
        ("2026-Q3", "US third-quarter growth revised", "2026-11-25", True),
        ("2026-11", "US retail sales slow as shoppers brace for holidays", "2026-11-17", False),
        ("2026-12", "CPI raises odds of a December hike", "2026-11-10", False),
        # 5월은 조동사 may와 구분하지 못해 통과한다. 알고 두는 한계다.
        ("2026-05", "Prices may rise", "2026-06-10", True),
        ("2026-01", "21월", "2026-02-10", False),
        ("2026-12", "US retail sales decline after Fed decision", "2027-01-13", False),
        ("2026-03", "GDP report lifts markets", "2026-04-26", False),
        ("2026-09", "Separate jobs report", "2026-10-02", False),
        ("2026-09", "Sept. jobs report", "2026-10-02", True),
        ("2026-11", "For release November 17, 2026", "2026-11-17", False),
        ("2025-10", "US retail sales rise in October", "2026-11-17", False),
        ("2026-10", "Retail sales, October 2025", "2026-11-17", False),
        ("2025-10", "Retail sales, October 2025", "2026-11-17", True),
        ("2025-12", "Retail sales, December 2025", "2026-01-15", True),
        ("2026-10", "Sales rose 3.1% in October from October 2025", "2026-11-17", True),
        ("2025-10", "Sales rose 3.1% in October from October 2025", "2026-11-17", False),
        ("2026-10", "Sales in October 2026 beat October 2025", "2026-11-17", True),
        ("2025-10", "Sales in October 2026 beat October 2025", "2026-11-17", False),
        ("2026-10", "10월 소매판매, 2025년 10월보다 증가", "2026-11-17", True),
        ("2026-10", "2025년 10월 소매판매", "2026-11-17", False),
        (
            "2026-Q3",
            "GDP grew in the third quarter, versus the third quarter of 2025",
            "2026-10-29",
            True,
        ),
        ("2020-Q3", "third-quarter growth revised", "2026-11-25", False),
        ("2025-Q4", "GDP, 4th Quarter 2025", "2026-01-29", True),
        ("2026-Q3", "2026년 3분기 성장률", "2026-10-29", True),
        ("2026-Q4", "fourth-quarter outlook", "2026-09-10", False),
    ],
)
def test_only_stated_periods_count(period, text, at, expected):
    assert _stated(period, text, at) is expected


def test_guessed_period_and_vague_topic_are_dropped(db, model):
    job = claim(db, "US retail sales slow as shoppers brace for holidays")
    model.replies += [
        answer("소매판매", "2026-11"),
        answer("물가", "2026-10"),
        answer("관세", "2026-10"),
    ]
    assert label_article(model, job) == Label(True, "발표", "소매판매", None)
    assert label_article(model, job) == Label(True, "발표", None, None)
    assert label_article(model, job) == Label(True, "발표", None, None)


@pytest.mark.parametrize(
    ("kind", "us", "expected"),
    [("발표", True, True), ("해설", True, False), ("시장", True, False), ("발표", False, False)],
)
def test_filter(db, model, kind, us, expected):
    model.replies.append(answer(kind=kind, us=us))
    assert label_article(model, claim(db, "headline")).is_event is expected


def test_bad_answer_is_asked_once_more(db, model):
    job = claim(db, "headline")
    model.replies += ["not json", answer()]
    assert label_article(model, job).is_event
    assert [x["temperature"] for x in model.sent] == [0, 0.3]
    model.replies += [answer(kind="모름"), {"us_economy": True}]
    with pytest.raises(RngdError, match="invalid_generation"):
        label_article(model, job)


def test_same_label_joins_without_model(db, model):
    add(db, model, "Retail sales up in October", SALES, "sales")
    job = claim(db, "October retail sales beat forecasts", days=20)
    match = match_event(db, model, job, Label(True, "발표", **SALES))
    assert (match.action, match.event_id, match.how) == ("attach", "sales", "label")
    assert model.sent == []
    apply(db, job, match, SALES)
    # 21일 뒤 다른 달은 비교할 카드가 없어 모델 없이 새 카드가 된다.
    other = SALES | {"period_key": "2026-11"}
    add(db, model, "Retail sales up in November", other, "next", days=21)
    assert model.sent == []


def test_model_compares_recent_cards_only(db, model):
    add(db, model, "Tariffs proposed", {}, "old", days=-8)
    add(db, model, "Tariffs on Mexico threatened", {}, "mexico")
    job = claim(db, "Trump threatens Mexico", days=1)
    model.replies.append({"event": 1, "relation": "후속"})
    match = match_event(db, model, job, Label(True, "발표"))
    assert [c["event_id"] for c in match.candidates] == ["mexico"]
    # 기사는 후속이라고 답해도 중복으로 붙인다.
    assert (match.action, match.relation, match.event_id) == ("attach", "중복", "mexico")
    assert apply(db, job, match, {})["event_id"] == "mexico"


@pytest.mark.parametrize("bad", [{"event": 9, "relation": "중복"}, {"event": 0, "relation": "중복"}])
def test_unknown_card_number_is_rejected(db, model, bad):
    add(db, model, "Tariffs proposed", {}, "tariff")
    job = claim(db, "Something else", days=1)
    model.replies += [bad, bad]
    with pytest.raises(RngdError):
        match_event(db, model, job, Label(True, "발표"))
    model.replies += [bad, {"event": 0, "relation": "신규"}]
    assert match_event(db, model, job, Label(True, "발표")).action == "create"


def test_later_headline_fills_missing_period(db, model):
    unknown = {"indicator": "소매판매", "period_key": None}
    add(db, model, "Retail sales slow", unknown, "sales")
    job = claim(db, "October retail sales slow", days=1)
    model.replies.append({"event": 1, "relation": "중복"})
    apply(db, job, match_event(db, model, job, Label(True, "발표", **SALES)), SALES)
    with db.transaction() as c:
        row = c.execute("SELECT period_key, revision FROM events").fetchone()
    assert tuple(row) == ("2026-10", 1)
    # 이제 공식 발표는 모델 없이 붙고, 기사로 만든 카드를 다시 쓴다.
    sent = len(model.sent)
    job = claim(db, "Advance Monthly Sales, October 2026", news=False, days=2)
    match = match_event(db, model, job, Label(True, "발표", **SALES))
    assert (match.action, match.relation) == ("update", "후속")
    event = apply(db, job, match, SALES)
    assert (event["event_id"], event["revision"], len(model.sent)) == ("sales", 2, sent)


def test_period_is_not_filled_for_another_indicator(db, model):
    add(db, model, "Tariffs proposed", {}, "tariff")
    job = claim(db, "October retail sales slow", days=1)
    model.replies.append({"event": 1, "relation": "중복"})
    apply(db, job, match_event(db, model, job, Label(True, "발표", **SALES)), SALES)
    with db.transaction() as c:
        assert tuple(c.execute("SELECT indicator, period_key FROM events").fetchone()) == (None, None)


def test_official_release_promotes_news_card(db, model):
    add(db, model, "Trade deal reached", {}, "deal")
    job = claim(db, "Statement on the trade deal", news=False, days=1)
    model.replies.append({"event": 1, "relation": "중복"})
    match = match_event(db, model, job, Label(True, "발표"))
    assert match.action == "promote"
    apply(db, job, match, {})
    job = claim(db, "Fact sheet on the trade deal", news=False, days=2)
    model.replies.append({"event": 1, "relation": "중복"})
    assert match_event(db, model, job, Label(True, "발표")).action == "attach"


def test_weekly_and_rate_labels_never_keep_a_month(db, model):
    job = claim(db, "Jobless claims fall in week ended October 31")
    model.replies += [answer("실업수당", "2026-10"), answer("금리결정", "2026-10")]
    assert [label_article(model, job).period_key for _ in range(2)] == [None, None]


def test_model_answer_points_to_the_numbered_card(db, model):
    for n, days in enumerate((-3, -1, -2)):
        job = claim(db, f"Policy {n}", days=days)
        if n:  # 첫 글은 비교할 카드가 없어 모델을 부르지 않는다.
            model.replies.append({"event": 0, "relation": "신규"})
        match = match_event(db, model, job, Label(True, "발표"))
        apply(db, job, match, {"title_ko": f"정책 {n}"}, f"p{n}")
    model.sent.clear()
    job = claim(db, "Policy again")
    model.replies.append({"event": 2, "relation": "중복"})
    match = match_event(db, model, job, Label(True, "발표"))
    assert [c["event_id"] for c in match.candidates] == ["p1", "p2", "p0"]
    text = model.sent[0]["messages"][1]["content"]
    assert (
        text.index("1. [2026-11-16] 정책 1") < text.index("2. [2026-11-15] 정책 2") < text.index("3. [")
    )
    assert match.event_id == "p2"


def test_same_indicator_survives_the_limit(db):
    for n in range(25):
        job = claim(db, f"card {n}", days=n / 10)
        topic = {"indicator": "GDP"} if n == 0 else {}
        decision = {"action": "create", "relation": "신규", "card": CARD | topic}
        db.apply_result(job["article_id"], job["tries"], decision, job["published_at"], new_id=f"e{n}")
    rows = db.compare_candidates(T + timedelta(days=2.4), indicator="GDP")
    assert len(rows) == 20
    assert [r["event_id"] for r in rows[:3]] == ["e0", "e24", "e23"]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [("중복", ("attach", "중복")), ("후속", ("update", "후속")), ("신규", ("attach", "중복"))],
)
def test_second_official_release_is_checked_for_news(db, model, reply, expected):
    add(db, model, "Advance Monthly Sales, October 2026", SALES, "sales", news=False)
    job = claim(db, "Statement on October 2026 retail sales", news=False, days=1)
    model.replies.append({"event": 0 if reply == "신규" else 1, "relation": reply})
    match = match_event(db, model, job, Label(True, "발표", **SALES))
    assert (match.action, match.relation) == expected
    assert match.event_id == "sales"


def test_two_workers_cannot_create_the_same_topic(db, model):
    first, second = claim(db, "October sales A"), claim(db, "October sales B")
    label = Label(True, "발표", **SALES)
    a, b = (match_event(db, model, job, label) for job in (first, second))
    apply(db, first, a, SALES, "a")
    with pytest.raises(StaleCandidate):
        apply(db, second, b, SALES, "b")
    again = match_event(db, model, second, label)
    assert apply(db, second, again, SALES)["event_id"] == "a"


def test_filled_period_makes_older_match_stale(db, model):
    add(db, model, "Retail sales slow", {"indicator": "소매판매"}, "sales")
    jobs = [claim(db, "October sales"), claim(db, "September sales")]
    topics = [SALES, SALES | {"period_key": "2026-09"}]
    model.replies += [{"event": 1, "relation": "중복"}] * 2
    found = [
        match_event(db, model, j, Label(True, "발표", **t)) for j, t in zip(jobs, topics, strict=True)
    ]
    apply(db, jobs[0], found[0], topics[0])
    with pytest.raises(StaleCandidate):
        apply(db, jobs[1], found[1], topics[1])


def put(db, name, days, topic):
    job = claim(db, name, days=days)
    decision = {"action": "create", "relation": "신규", "card": CARD | topic}
    db.apply_result(job["article_id"], job["tries"], decision, job["published_at"], new_id=name)


def test_candidates_exclude_known_differences_and_far_cards(db):
    put(db, "other-month", 0, SALES | {"period_key": "2026-09"})
    put(db, "other-topic", 0, {"indicator": "GDP"})
    put(db, "no-month", 1, {"indicator": "소매판매"})
    put(db, "no-topic", 1.5, {})
    put(db, "too-late", 10, {})
    rows = db.compare_candidates(T + timedelta(days=2), **SALES)
    assert [r["event_id"] for r in rows] == ["no-month", "no-topic"]


def test_model_sees_body_and_card_topic(db, model):
    add(db, model, "Advance Monthly Sales, October 2026", SALES, "sales", news=False)
    job = claim(db, "Annex to the sales release", news=False, days=1, body="BODY-TEXT " * 80)
    model.replies += [answer(), {"event": 0, "relation": "신규"}]
    match_event(db, model, job, label_article(model, job))
    label, compare = (x["messages"][1]["content"] for x in model.sent)
    assert "BODY-TEXT" in label
    assert "BODY-TEXT" in compare
    assert "(소매판매 2026-10)" in compare


@pytest.mark.parametrize("order", ["fill-then-create", "create-then-fill"])
def test_filling_and_creating_cannot_share_a_topic(db, model, order):
    add(db, model, "Retail sales slow", {"indicator": "소매판매"}, "sales")
    jobs = [claim(db, "October sales A"), claim(db, "October sales B")]
    label = Label(True, "발표", **SALES)
    model.replies += [{"event": 1, "relation": "중복"}, {"event": 0, "relation": "신규"}]
    work = [(job, match_event(db, model, job, label)) for job in jobs]
    if order == "create-then-fill":
        work.reverse()
    apply(db, *work[0], SALES, "b" if order == "create-then-fill" else None)
    with pytest.raises(StaleCandidate):
        apply(db, *work[1], SALES, "c")
    job = work[1][0]
    again = match_event(db, model, job, label)
    assert again.how == "label"
    apply(db, job, again, SALES)
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM events WHERE period_key='2026-10'").fetchone()[0] == 1


def test_promoting_cannot_take_a_topic_another_card_just_took(db, model):
    add(db, model, "Something about shoppers", {}, "vague")
    official = claim(db, "Advance Monthly Sales, October 2026", news=False)
    news = claim(db, "October sales")
    label = Label(True, "발표", **SALES)
    model.replies += [{"event": 1, "relation": "중복"}, {"event": 0, "relation": "신규"}]
    a, b = (match_event(db, model, job, label) for job in (official, news))
    apply(db, news, b, SALES, "sales")
    with pytest.raises(StaleCandidate):
        apply(db, official, a, SALES)
    assert apply(db, official, match_event(db, model, official, label), SALES)["event_id"] == "sales"


def test_same_topic_in_another_country_does_not_block_a_card(db):
    topic = {"indicator": "CPI", "period_key": "2026-10"}
    put(db, "uk", 0, topic | {"country": "영국"})
    job = claim(db, "US CPI", days=1)
    found = db.find_candidates(job["title"], country="미국", **topic)
    assert found == []
    decision = {"action": "create", "relation": "신규", "card": CARD | topic | {"country": "미국"}}
    event = db.apply_result(
        job["article_id"], job["tries"], decision, job["published_at"], new_id="us", candidates=found
    )
    assert event["event_id"] == "us"
