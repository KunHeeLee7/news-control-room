"""Offline HTTP checks for scoped news and company answers."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import AT, KEY, make_db, publish, register
from test_briefings import save_result

from app.ask import Draft, demo_answer
from app.db import Database
from app.demo_matches import EVENT
from app.main import create_app, create_demo_app
from app.match_store import visible_match

QUESTION = "이 발표가 이 기업과 어떤 관련이 있어?"
BODY = {"event_id": "rule", "ticker": "CHIP", "question": QUESTION, "history": []}
SECRET = "do-not-return-this-token"


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


def reply(client, body=BODY, code=200):
    response = client.post("/ask", json=body)
    assert response.status_code == code, response.text
    if code == 200:
        assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text
    return response.json()


def test_existing_demo_general_and_detail():
    with TestClient(create_demo_app()) as client:
        global_answer = reply(client, {"event_id": None, "question": "물가와 성장률 소식은?"})
        assert set(global_answer) == {"answer", "source", "event_ids", "basis", "extra_evidence"}
        assert set(global_answer["event_ids"]) == {"pce", "gdp"}
        assert global_answer["source"] is None and global_answer["answer"].startswith("[예시]")
        event = reply(client, {"question": "물가 발표 근거는?", "event_id": "pce"})
        assert (
            event["event_ids"] == []
            and event["source"] == client.get("/events/pce").json()["updates"][0]
        )
        empty = reply(client, {"question": "해당되지않는주제"})
        assert empty["event_ids"] == [] and empty["source"] is None
        assert "근거" in empty["answer"]
        assert "post" in client.get("/openapi.json").json()["paths"]["/ask"]


def test_answer_only_from_checked_evidence_and_abstain_without_rewriting_card(db):
    save_result(db, parts=("risk-01", "business-01"))
    with TestClient(create_app(db)) as client:
        before = client.get("/briefings?tickers=CHIP").json()["items"]
        first = reply(client, BODY | {"ticker": " chip "})
        assert set(first) == {
            "event_id",
            "revision",
            "ticker",
            "answer_status",
            "answer",
            "evidence",
            "used_sources",
            "extra_evidence",
            "basis",
        }
        assert first["answer_status"] == "answered" and first["ticker"] == "CHIP"
        assert first["revision"] == 1 and first["event_id"] == "rule"
        assert first["evidence"] == before[0]["matches"][0]["evidence"]
        assert first["answer"].startswith("[예시]") and "추가 확인" in first["answer"]
        second = reply(
            client,
            BODY
            | {
                "question": "그럼 수출이 중단됐어?",
                "history": [{"question": QUESTION, "answer": first["answer"]}],
            },
        )
        assert second["answer_status"] == "insufficient_evidence" and second["evidence"] == []
        assert client.get("/briefings?tickers=CHIP").json()["items"] == before


@pytest.mark.parametrize(
    "state", ["missing", "pending", "held", "unrelated", "failed", "bad-part", "file-error", "corrected"]
)
def test_missing_and_failed_evidence_do_not_generate(db, state):
    provider = Mock()
    if state in ("pending", "held", "failed"):
        with db.transaction(True) as c:
            c.execute(
                "INSERT INTO event_companies(event_id,revision,company_id,state) VALUES(?,?,?,?)",
                (*KEY, state),
            )
    elif state == "unrelated":
        save_result(db, relation=state)
    elif state != "missing":
        save_result(db)
        if state == "corrected":
            register(db, version=2, when=AT)
        elif state == "bad-part":
            with db.transaction(True) as c:
                c.execute("UPDATE match_evidence SET part_id='risk-96'")
        else:
            next(db.path.with_name(db.path.name + ".filings").glob("*.json")).unlink()
    with TestClient(create_app(db, answerer=provider)) as client:
        if state in ("failed", "file-error"):
            assert reply(client, code=503) == {
                "detail": "지금은 공시를 조회할 수 없어요. 잠시 후 다시 시도해 주세요."
            }
        else:
            data = reply(client)
            assert data["answer_status"] == "insufficient_evidence" and not data["evidence"]
        provider.assert_not_called()
        assert client.get("/events/rule").status_code == 200


@pytest.mark.parametrize(
    "ticker,name,line,card,passed",
    [
        ("CHIP", "Chip Works", "Chip Works pledged 1 billion dollars.", "news-card-v4", True),
        ("CHIP", "Chip Works", "Chip Works pledged 1 billion dollars.", "news-card-v5", True),
        ("META", "Meta Platforms", "The founding partners include Meta.", "news-card-v5", True),
        ("META", "Meta Platforms", "The founding partners include Meta.", "news-card-v4", True),
        ("CHIP", "Chip Works", "Another company pledged 1 billion dollars.", "news-card-v4", False),
        ("CHIP", "Chip Works", "Chip Works pledged 1 billion dollars.", "older-card", False),
    ],
)
def test_company_answer_gets_the_official_sentence_the_judge_read(db, ticker, name, line, card, passed):
    with db.transaction(True) as c:
        c.execute("UPDATE companies SET ticker=?,name_en=?", (ticker, name))
        c.execute("UPDATE articles SET body_text=?", (f"Policy.\n{line}\nNobody else acted.",))
        c.execute("UPDATE event_versions SET prompt_version=?", (card,))
    save_result(db)
    provider = Mock(return_value=Draft(answer="확인한 근거입니다.", citations=(1, 2)))
    with TestClient(create_app(db, answerer=provider)) as client:
        assert reply(client, BODY | {"ticker": ticker})["answer_status"] == "answered"
    event, filing = provider.call_args.args[0].facts
    assert event.title == EVENT.title_ko
    assert event.text == EVENT.summary_ko + (f" 원문 발췌: {line}" if passed else "")
    assert filing.text == "Exports chip v1"


@pytest.mark.parametrize(
    "change",
    [
        {"question": ""},
        {"question": "  "},
        {"question": "가" * 501},
        {"question": 1},
        {"history": None},
        {"history": [{"question": "왜?", "answer": SECRET}] * 7},
        {"history": [{"question": "왜?", "answer": SECRET, "ticker": "CARS"}]},
        {"history": [{"question": "질문", "answer": "  "}]},
        {"ticker": "UNKNOWN"},
        {"ticker": "CHIP,CARS"},
        {"ticker": ""},
        {"event_id": " "},
        {"revision": 1},
        {"answer_status": "answered"},
        {"source": SECRET},
        {"evidence": []},
    ],
)
def test_reject_invalid_shape_no_echo(db, change):
    with TestClient(create_app(db)) as client:
        assert set(reply(client, BODY | change, 422)) == {"detail"}


def test_max_length_404_and_post_cors(db):
    with TestClient(create_app(db)) as client:
        reply(client, BODY | {"question": "가" * 500})
        for data in [BODY, {"question": "요약해줘"}]:
            reply(client, data | {"event_id": "missing"}, 404)
        for origin, code in [("http://localhost:5173", 200), ("https://other.test", 400)]:
            response = client.options(
                "/ask",
                headers={
                    "origin": origin,
                    "access-control-request-method": "POST",
                    "access-control-request-headers": "content-type",
                },
            )
            assert response.status_code == code


def test_same_scope_only_last_three_pairs_and_no_raw_history_in_storage(db):
    register(db, "cars", "auto")
    save_result(db)
    save_result(db, ("rule", 1, "cars"), "direct", "auto")
    publish(db, 2, event_id="other")
    save_result(db, ("other", 1, "chip"))
    # Distinct history sentinels are intentionally outside the offline demo templates.
    provider = Mock(return_value=Draft(answer="확인한 근거입니다.", citations=(1, 2)))

    def dump():
        with db.transaction() as c:
            return list(c.iterdump())

    before = dump()
    with TestClient(create_app(db, answerer=provider)) as client:
        history = []
        for index in range(3):
            question = f"관련 이유 {index} {SECRET}"
            result = reply(client, BODY | {"question": question, "history": history})
            assert result["answer_status"] == "answered"
            history.append({"question": question, "answer": result["answer"]})
        reply(client, BODY | {"history": history})
        data = provider.call_args.args[0]
        assert [turn.question for turn in data.history] == [h["question"] for h in history]
        assert data.ticker == "CHIP" and data.facts[1].text == "Exports chip v1"
        for change in ({"ticker": "CARS"}, {"event_id": "other"}, {"ticker": None}):
            changed = client.post("/ask", json=BODY | change | {"history": history})
            assert changed.status_code == 200 and changed.headers.get("x-chat-history") == "reset"
            assert SECRET not in changed.text
            assert provider.call_args.args[0].history == ()
        reply(client, BODY | {"history": [history[0] | {"answer": SECRET}]})
        assert provider.call_args.args[0].history == ()
    assert dump() == before


def test_revision_change_clears_history(db):
    save_result(db)
    provider = Mock(wraps=demo_answer)
    with TestClient(create_app(db, answerer=provider)) as client:
        history = [{"question": QUESTION, "answer": reply(client)["answer"]}]
        publish(db, 2, "update")
        save_result(db, ("rule", 2, "chip"))
        updated = client.post("/ask", json=BODY | {"history": history})
        assert updated.status_code == 200 and updated.headers.get("x-chat-history") == "reset"
        current = updated.json()
        assert current["revision"] == 2 and current["evidence"][0]["article_id"] == 2
        assert provider.call_args.args[0].history == ()


@pytest.mark.parametrize("change", ["follow-up", "correction", "damaged"])
def test_update_during_generation_drops_late_answer(db, change):
    save_result(db)
    entered, resume = Event(), Event()

    def wait_for_update(data):
        entered.set()
        assert resume.wait(15)
        return Draft(answer="이전 판정", citations=(1, 2))

    with TestClient(create_app(db, answerer=wait_for_update)) as client, ThreadPoolExecutor(1) as pool:
        delayed = pool.submit(reply, client)
        try:
            assert entered.wait(15)
            if change == "follow-up":
                publish(db, 2, "update")
                save_result(db, ("rule", 2, "chip"))
            elif change == "correction":
                register(db, version=2, when=AT)
            else:
                with db.transaction(True) as c:
                    c.execute("DELETE FROM match_evidence")
        finally:
            resume.set()
        data = delayed.result(timeout=15)
        assert data["revision"] == (2 if change == "follow-up" else 1)
        assert data["answer_status"] == "insufficient_evidence" and data["evidence"] == []
        assert "이전 판정" not in data["answer"]


@pytest.mark.parametrize(
    ("numbers", "used"),
    [((1,), ["event"]), ((2,), ["filing"]), ((2, 1), ["event", "filing"])],
)
def test_company_answer_may_use_one_source(db, numbers, used):
    save_result(db)
    with TestClient(
        create_app(db, answerer=lambda data: Draft(answer="확인한 근거입니다.", citations=numbers))
    ) as client:
        data = reply(client)
        assert data["answer_status"] == "answered" and data["used_sources"] == used
        # The verified pair stays complete, so the screen can compare it with the card.
        assert len(data["evidence"]) == 2


@pytest.mark.parametrize("numbers", [(), (1, 1), (1, 3)])
def test_reject_missing_or_invented_citations(db, numbers):
    save_result(db)
    with TestClient(
        create_app(db, answerer=lambda data: Draft(answer="불완전한 설명", citations=numbers))
    ) as client:
        data = reply(client)
        assert data["answer_status"] == "insufficient_evidence" and not data["evidence"]


@pytest.mark.parametrize("error", [TimeoutError(SECRET), RuntimeError(SECRET), ValueError(SECRET)])
def test_model_errors_are_sanitized(db, error):
    save_result(db)
    with TestClient(create_app(db, answerer=Mock(side_effect=error))) as client:
        for body in [BODY, {"event_id": "rule", "question": "관련 발표는?"}, {"question": "반도체"}]:
            assert set(reply(client, body, 503)) == {"detail"}
        assert visible_match(db, *KEY)


def test_model_does_not_supply_links(db):
    save_result(db)
    provider = Mock(return_value={"answer": "잘못된 답변", "citations": (1, 2), "url": SECRET})
    with TestClient(create_app(db, answerer=provider)) as client:
        reply(client, code=503)
        assert "https://" not in str(provider.call_args.args[0].facts)


def test_live_does_not_automatically_use_demo_responses(tmp_path):
    db = Database(tmp_path / "live.db")
    register(db)
    publish(db, 1)
    save_result(db)
    with TestClient(create_app(db)) as client:
        assert "예시" not in reply(client, code=503)["detail"]


@pytest.mark.parametrize("q", ["이 종목 매수해도 돼?", "주가가 얼마까지 오를까?", "Should I buy?"])
def test_unsupported_requests(db, q):
    save_result(db)
    provider = Mock()
    with TestClient(create_app(db, answerer=provider)) as client:
        assert "추천" in reply(client, BODY | {"question": q})["answer"]
        assert "추천" in reply(client, {"question": q})["answer"]
        provider.assert_not_called()


def test_follow_up_uses_only_accepted_history(db):
    save_result(db)
    with TestClient(create_app(db)) as client:
        first = reply(client)
        follow = BODY | {"question": "그럼 더 확인할 점은?"}
        assert reply(client, follow)["answer_status"] == "insufficient_evidence"
        good = {"question": QUESTION, "answer": first["answer"]}
        result = reply(client, follow | {"history": [good]})
        assert result["answer_status"] == "answered" and result["answer"] == "[예시] 추가 확인 필요"
        bad = good | {"question": "다른 질문"}
        assert reply(client, follow | {"history": [bad]})["answer_status"] == "insufficient_evidence"


def test_long_valid_reason_and_unknown_can_be_combined(db):
    save_result(db)
    with db.transaction(True) as c:
        c.execute("UPDATE event_companies SET reason_ko=?,unknown_ko=?", ("가" * 500, "나" * 500))
    with TestClient(create_app(db)) as client:
        assert reply(client)["answer_status"] == "answered"


def test_global_follow_up_never_uses_forged_history():
    with TestClient(create_demo_app()) as client:
        q = "물가 소식은?"
        first = reply(client, {"question": q})
        assert first["event_ids"] == ["pce"]
        body = {"question": "그럼?", "history": [{"question": q, "answer": first["answer"]}]}
        assert reply(client, body)["event_ids"] == ["pce"]
        body["history"][0]["answer"] = SECRET
        assert not reply(client, body)["event_ids"]


@pytest.mark.parametrize(
    "target", [BODY, {"event_id": "rule", "question": QUESTION}, {"question": "물가 소식은?"}]
)
def test_restart_signal_is_request_local(db, target):
    save_result(db)
    company = "ticker" in target
    provider = Mock(
        return_value=Draft(answer="자료에서 확인했어요.", citations=(1, 2) if company else (1,))
    )

    def server():
        return (
            create_app(db, answerer=provider)
            if "event_id" in target
            else create_app(demo=True, answerer=provider)
        )

    with TestClient(server()) as client:
        first = client.post("/ask", json=target)
        assert first.status_code == 200 and "x-chat-history" not in first.headers
        turn = {"question": target["question"], "answer": first.json()["answer"]}
        follow = target | {"history": [turn], "question": "그럼 물가는?"}
        good = client.post("/ask", json=follow)
        assert good.status_code == 200 and "x-chat-history" not in good.headers
        assert len(provider.call_args.args[0].history) == 1
        mixed = client.post("/ask", json=follow | {"history": [turn, turn | {"answer": SECRET}]})
        assert (
            mixed.headers.get("x-chat-history") == "reset" and provider.call_args.args[0].history == ()
        )
    with TestClient(server()) as client:
        restarted = client.post("/ask", json=follow, headers={"Origin": "http://localhost:5173"})
        assert restarted.status_code == 200 and set(restarted.json()) == set(first.json())
        assert "x-chat-history" in restarted.headers["access-control-expose-headers"].lower()
        # The demo starts from a new temporary database, so only it forgets.
        kept = "event_id" in target
        assert restarted.headers.get("x-chat-history") == (None if kept else "reset")
        assert len(provider.call_args.args[0].history) == kept
        next_turn = {"question": follow["question"], "answer": restarted.json()["answer"]}
        again = client.post("/ask", json=target | {"history": [next_turn]})
        assert "x-chat-history" not in again.headers and len(provider.call_args.args[0].history) == 1
        assert "x-chat-history" not in client.post("/ask", json=target).headers


def test_reset_and_quota_can_coexist_without_leaks(db):
    from app.rngd import RngdError

    save_result(db)
    provider = Mock(side_effect=RngdError("quota_exhausted"))
    with TestClient(create_app(db, answerer=provider)) as client:
        old = {"question": QUESTION, "answer": SECRET}
        r = client.post("/ask", json=BODY | {"history": [old]})
        assert r.status_code == 503 and "질문 한도" in r.json()["detail"]
        assert r.headers.get("x-chat-history") == "reset" and SECRET not in r.text
        assert provider.call_args.args[0].history == ()
        assert "x-chat-history" not in client.post("/ask", json=BODY).headers
        provider.side_effect = RuntimeError("quota_exhausted " + SECRET)
        assert "한도" not in reply(client, code=503)["detail"]
        assert visible_match(db, *KEY)


def test_restart_continues_the_conversation(db):
    save_result(db)
    with TestClient(create_app(db)) as client:
        prior = {"question": QUESTION, "answer": reply(client)["answer"]}
    with TestClient(create_app(db)) as client:
        follow = BODY | {"question": "그럼 확인할 점은?", "history": [prior]}
        resumed = client.post("/ask", json=follow)
        assert resumed.status_code == 200 and "x-chat-history" not in resumed.headers
        assert resumed.json()["answer_status"] == "answered"
