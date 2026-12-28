"""Offline checks for question-time retrieval. Vectors are word counts, not a real model."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from time import perf_counter
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from match_cases import AT, make_db
from test_ask import BODY, reply
from test_briefings import save_result

from app.amounts import claims, unsupported
from app.ask import PASSAGE, Draft
from app.company_knowledge import load_version
from app.filing_index import FilingIndex
from app.main import create_app
from app.passages import NEWS_LIMIT, SIZE, FirmFound, Found, Retriever, split
from app.rngd import RngdError

WORDS = ("steel", "coal", "wheat", "copper", "solar", "ships", "trucks", "banks", "farms", "ports")
LONG = "\n\n".join(f"The {word} program " + f"covers {word} items. " * 38 for word in WORDS)


def vector(text):
    return [float(text.lower().count(word)) + 0.01 for word in WORDS]


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path)


def body_text(db, text):
    with db.transaction(True) as c:
        c.execute("UPDATE articles SET body_text=?", (text,))


def retriever(**change):
    embed = Mock(side_effect=lambda text: vector(text.partition("Query: ")[2]))
    batch = Mock(side_effect=lambda texts: [vector(text) for text in texts])
    return Retriever(**({"embed": embed, "embed_batch": batch, "model": "m", "dimension": 10} | change))


def test_split_keeps_every_word_and_the_size_limit():
    text = "Title line\n\n" + "One sentence here. " * 200 + "\n\n" + "x" * 2500
    parts = split(text)
    assert all(0 < len(part) <= SIZE for part in parts)
    assert "".join("".join(parts).split()) == "".join(text.split())
    assert split(" \n\n ") == []


def test_long_article_returns_the_matching_passages_and_indexes_once(db):
    body_text(db, LONG)
    find = retriever()
    first = find(db, "copper 얼마야?", article_id=1)
    assert 0 < len(first.news) <= NEWS_LIMIT < len(split(LONG))
    assert any("copper" in part for part in first.news)
    assert list(first.news) == [part for part in split(LONG) if part in first.news]
    find(db, "ports?", article_id=1)
    assert find.embed_batch.call_count == 1 and find.embed.call_count == 2
    # A changed body never returns text that SQLite no longer holds.
    body_text(db, LONG.replace("copper", "nickel"))
    assert not any("copper" in part for part in find(db, "copper?", article_id=1).news)
    assert find.embed_batch.call_count == 2


def test_short_article_needs_no_model_call(db):
    find = retriever()
    assert find(db, "뭐야?", article_id=1).news and not find.embed.called


def test_index_failure_falls_back_but_model_error_does_not(db, monkeypatch):
    body_text(db, LONG)
    broken = Mock(side_effect=RuntimeError("private question"))
    monkeypatch.setattr("app.vectors.VectorStore", broken)
    assert retriever()(db, "copper", article_id=1) == Found()
    monkeypatch.undo()
    with pytest.raises(RngdError):
        retriever(embed=Mock(side_effect=RngdError("timeout")))(db, "copper", article_id=1)


def test_event_answer_uses_passages_and_keeps_one_source(db):
    provider = Mock(return_value=Draft(answer="마이크론은 5천만 달러를 약속했어요.", citations=(2,)))
    find = Mock(return_value=Found(news=("Micron pledged $50M.",)))
    with TestClient(create_app(db, answerer=provider, retriever=find)) as client:
        ask = {"event_id": "rule", "question": "마이크론은 얼마를 약속했어?"}
        first = reply(client, ask)
        assert "5천만" in first["answer"] and first["source"]["url"] and first["event_ids"] == []
        assert provider.call_args.args[0].facts[1].title == PASSAGE
        turn = {"question": ask["question"], "answer": first["answer"]}
        reply(client, ask | {"question": "그럼 AMD는?", "history": [turn]})
        assert find.call_args.args[1] == ask["question"] + "\n그럼 AMD는?"
        # The magnitude must match a source. 5억 is ten times too much.
        provider.return_value = Draft(answer="마이크론은 5억 달러를 약속했어요.", citations=(2,))
        assert reply(client, ask)["source"] is None


def test_company_answer_lists_only_cited_extra_filings(db):
    save_result(db)
    parts = load_version(db, 1, company_id="chip", document_id="report")
    provider = Mock(return_value=Draft(answer="확인한 근거입니다.", citations=(1, 2)))
    find = Mock(return_value=Found(news=("Exact words.",), filings=parts))
    with TestClient(create_app(db, answerer=provider, retriever=find)) as client:
        card = client.get("/briefings?tickers=CHIP").json()["items"][0]["matches"][0]
        first = reply(client)
        assert first["evidence"] == card["evidence"] and first["extra_evidence"] == []
        data = provider.call_args.args[0]
        assert len(data.facts) == len(data.published_on) == 1 + len(parts)
        assert "Exact words." in data.facts[0].text
        assert find.call_args.kwargs["company_id"] == "chip"
        provider.return_value = Draft(answer="확인한 근거입니다.", citations=(1, 2, 3))
        extra = reply(client)["extra_evidence"]
        assert len(extra) == 1 and extra[0]["part_id"] != card["evidence"][1]["part_id"]
        provider.return_value = Draft(answer="확인한 근거입니다.", citations=(3,))
        only = reply(client)
        assert only["used_sources"] == [] and len(only["extra_evidence"]) == 1


@pytest.mark.parametrize(
    ("code", "status", "word"), [("quota_exhausted", None, "한도"), ("x", 429, "많아")]
)
def test_retrieval_limits_use_the_same_messages(db, code, status, word):
    find = Mock(side_effect=RngdError(code, status))
    with TestClient(create_app(db, answerer=Mock(), retriever=find)) as client:
        assert word in reply(client, {"event_id": "rule", "question": "뭐야?"}, 503)["detail"]


def test_table_unit_is_named_once():
    table = ["(Dollars in millions) Q4 26 Q4 25", "Revenue $ 35,442 $ 18,015"]
    assert not unsupported("매출은 354억 4,200만 달러예요.", table)
    assert unsupported("매출은 3,544억 달러예요.", table)
    assert unsupported("매출은 354억 4,200만 달러예요.", table[1:])


def test_restricted_question_never_searches(db):
    save_result(db)
    find = Mock(return_value=Found())
    provider = Mock(return_value=Draft(answer="확인한 근거입니다.", citations=(1, 2)))
    with TestClient(create_app(db, answerer=provider, retriever=find)) as client:
        reply(client, BODY | {"question": "지금 사도 돼?"})
        reply(client, {"event_id": "rule", "question": "지금 사도 돼?"})
        assert not find.called
        reply(client)
        assert find.called


def test_company_search_uses_the_real_filing_index(db):
    with closing(FilingIndex(db, model="m", dimension=10)) as index:
        index.index_version("chip", "report", 1, embed=vector)
    find = retriever()
    found = find(db, "steel?", article_id=1, company_id="chip", event_at=AT)
    assert {p.document_id for p in found.filings} == {"report"} and len(found.filings) == 2
    assert find.embed.call_args.args[0].startswith("Instruct: Given a question about a company")
    # Before the filing was published there is nothing to search and nothing to pay for.
    find = retriever()
    early = find(db, "steel?", article_id=1, company_id="chip", event_at="2023-01-01T00:00:00Z")
    assert early.filings == () and not find.embed.called


def test_figure_only_in_the_title_is_supported(db):
    with db.transaction(True) as c:
        c.execute(
            "UPDATE events SET title_ko='마이크론에 5천만 달러 지원', summary_ko='지원을 확정했다.'"
        )
    provider = Mock(return_value=Draft(answer="마이크론은 5천만 달러를 지원받아요.", citations=(1,)))
    find = Mock(return_value=Found())
    find.firm.return_value = FirmFound(("rule",))
    with TestClient(create_app(db, answerer=provider, retriever=find)) as client:
        for scope in ({"event_id": "rule"}, {}):
            assert "5천만" in reply(client, scope | {"question": "마이크론 지원 얼마야?"})["answer"]


def test_the_last_call_is_kept_for_the_answer(db):
    body_text(db, LONG)
    for left in (1, 2):
        find = retriever(room=lambda left=left: left)
        assert find(db, "copper?", article_id=1) == Found()
        assert not find.embed.called and not find.embed_batch.called
    # A short article needs no call, so a company question keeps it even without room to search filings.
    body_text(db, "Short official text.")
    find = retriever(room=lambda: 1)
    assert find(db, "steel?", article_id=1, company_id="chip", event_at=AT).news
    body_text(db, LONG)
    assert retriever(room=lambda: 3)(db, "copper?", article_id=1).news


def test_failed_batch_does_not_repeat_finished_ones(db):
    body_text(db, "\n\n".join(f"Item {i} " + "steel coal " * 75 for i in range(40)))
    sizes = []

    def batch(texts):
        sizes.append(len(texts))
        if len(sizes) == 2:
            raise RngdError("timeout")
        return [vector(text) for text in texts]

    find = retriever(embed_batch=batch)
    with pytest.raises(RngdError):
        find(db, "steel?", article_id=1)
    assert find(db, "steel?", article_id=1).news
    assert sizes == [32, 8, 8]


def test_slow_model_does_not_block_other_questions(db):
    body_text(db, LONG)
    retriever()(db, "steel?", article_id=1)
    both = Barrier(2, timeout=20)  # Passes only when two model calls overlap.

    def slow(text):
        both.wait()
        return vector(text)

    find = retriever(embed=slow)
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(find, db, "steel?", article_id=1) for _ in range(2)]
        assert all(job.result().news for job in jobs)


@pytest.mark.parametrize(
    ("english", "korean"),
    [
        ("$50M each", "5천만 달러"),
        ("$1.5 trillion", "1조 5,000억 달러"),
        ("$1,776", "1776달러"),
        ("3-1/2 to 3-3/4 percent", "3.5~3.75%"),
        ("3½ percent", "3.5퍼센트"),
        ("25 basis points", "0.25%포인트"),
        ("$125 million", "1억 2500만 달러"),
        ("$35 million", "3천5백만 달러"),
        ("$120 billion", "1천2백억 달러"),
        ("$1.5 to $2 billion", "15억~20억 달러"),
        ("25-percent", "25%"),
        ("25 cents", "0.25달러"),
        ("$45,000", "4만 5,000달러"),
        ("$305,200", "30만 5,200달러"),
        ("$1.5 to $2 billion", "15~20억 달러"),
        ("$1 million to $2 million", "100~200만 달러"),
        ("$5,000 to $10,000", "5,000~1만 달러"),
        ("$500,000 to $5 million", "50만 달러에서 500만 달러"),
        ("12 billion U.S. dollars", "120억 달러"),
        ("$5 to $100,000", "5달러에서 10만 달러"),
    ],
)
def test_same_amount_across_languages(english, korean):
    assert claims(english) and claims(english) == claims(korean)
    assert not unsupported(korean, [english])
    assert unsupported("7억 달러와 9%", [english])


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("5억 달러", "$50 million"),
        ("100억~20억 달러", "$1 billion to $2 billion"),
        ("3,544억 달러", "(Dollars in millions) $ 35,442"),
        ("20억 2,500만 달러", "Dollars in millions. Fiscal 2025 revenue $ 18,015"),
    ],
)
def test_wrong_magnitude_is_caught(answer, source):
    assert unsupported(answer, [source])


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("5%", "down five percent"),
        ("12%", "Percent of revenue | 12 | 15"),
        ("약 12억 달러", "$1.23 billion"),
    ],
)
def test_loosely_written_source_is_not_rejected(answer, source):
    assert not unsupported(answer, [source])


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("약 354억 달러", "(Dollars in millions) Revenue $ 35,442"),
        ("300억 달러 이상", "$30.04 billion"),
        ("300억 달러에 가까운", "$29.9 billion"),
        ("3.5~3.75%", "3\u20111/2 to 3\u20113/4 percent"),
        ("20%", "twenty percent"),
        ("0.75%포인트", "three-quarters of a percentage point"),
        ("10억 달러", "one billion dollars"),
    ],
)
def test_rounded_and_spelled_amounts(answer, source):
    assert not unsupported(answer, [source])


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("100억 달러", "one billion dollars"),
        ("500 million 달러", "$50 million"),
        ("50여억 달러", "$50 million"),
        ("1,200억 달러", "12 billion U.S. dollars"),
        ("5,000억 달러", "$500,000 to $5 million"),
    ],
)
def test_spelled_and_mixed_magnitudes_are_checked(answer, source):
    assert unsupported(answer, [source])


def test_long_number_rows_are_fast():
    # Backtracking into these rows once took minutes and blocked the server.
    rows = ["17,034 10,608 13,771 46,221 28,102 " * 40, "1" * 400, "12,15," * 200, "3-1-2-4-" * 200]
    began = perf_counter()
    unsupported("매출은 5억 달러예요.", rows)
    assert perf_counter() - began < 5


def test_question_amount_is_not_evidence():
    asked = "마이크론이 5억 달러 약속했어?"
    assert unsupported("네, 5억 달러를 약속했어요.", ["$50 million"], asked)
    assert not unsupported("5억 달러가 아니라 5천만 달러예요.", ["$50 million"], asked)
    for right in (
        "5억 달러는 틀린 금액이에요. 실제로는 5천만 달러예요.",
        "5억 달러는 맞지 않아요. 5천만 달러예요.",
        "아니에요, 5억 달러보다 적은 5천만 달러예요.",
    ):
        assert not unsupported(right, ["$50 million"], asked)
    rate = ["$50 million at 5 percent"]
    assert unsupported("네, 5억 달러를 약속했고 금리는 5%예요.", rate, asked)
    assert unsupported("5억 달러를 약속했고 5천만 달러도 냈어요.", rate, asked)
    assert not unsupported("100달러에서 500만 달러까지예요.", ["from $100 to $5 million"])
    assert not unsupported("500달러와 200만 달러예요.", ["fines of $500 and $2 million"])
