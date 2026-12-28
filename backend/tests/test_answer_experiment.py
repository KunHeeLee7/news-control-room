"""Gemma /ask experiment tests without secrets, live calls or user data."""

import hashlib
import json
import sys
from unittest.mock import Mock

import pytest

from app import answer_experiment as run
from app import company_knowledge as ck
from app.rngd import RngdError

FIRST = '{"answer":"발표와 공시는 중국 수출 허가와 관련돼요.","citations":[1,2]}'
FOLLOW = '{"answer":"공시에서는 A100과 H100을 언급했어요.","citations":[2,1]}'
HOLD = '{"answer":null,"citations":[]}'


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    data = ck._encode((("Item 1", "Company"), *(("Item 1A", f"Risk {n} A100 H100") for n in range(288))))
    digest = hashlib.sha256(data).hexdigest()
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({"snapshot_sha256": digest}))
    monkeypatch.setattr(ck, "LAYOUT", layout)
    monkeypatch.setattr(ck, "DEMO_PATH", tmp_path / "nvda.sqlite3")
    folder = tmp_path / "nvda.sqlite3.filings"
    folder.mkdir()
    (folder / (digest + ".json")).write_bytes(data)
    return tmp_path


def test_dates_and_history_no_fourth_call(corpus):
    client = Mock()
    client.generate.side_effect = [FIRST, FOLLOW, HOLD]
    rows = []
    assert run.check(run.prepare(corpus), client, rows)
    assert client.generate.call_count == 3
    assert [row["evidence"] for row in rows] == [2, 2, 0, 0]
    for i, call in enumerate(client.generate.call_args_list):
        body = json.loads(call.args[0].splitlines()[-1])
        assert run.PROMPT_VERSION == 6
        assert list(body)[-1] == "question"
        assert ("이어 묻는 질문입니다" in call.args[0]) == (i > 0)
        # Issue 4. A fixed two-part outline made each follow-up repeat the first answer.
        assert ("두 번째 문장은" in call.args[0]) == (i == 0)
        assert "citations" in call.args[0] and "[1,2]" in call.args[0]
        assert ("연관성을 물었다면" in call.args[0]) == (i == 0)
        assert (
            "2023년 10월 17일 기준 원문" in call.args[0] and "2023년 2월 24일 공시 당시" in call.args[0]
        )
        assert "원문 기준일" in call.args[0] and "최초 발표일" in call.args[0]
        assert body["question"] == run.QUESTIONS[i]
        assert len(body["history"]) == i
        assert [(f["number"], f["kind"], f["published_on"]) for f in body["facts"]] == [
            (1, "event", "2023-10-17"),
            (2, "filing", "2023-02-24"),
        ]
        assert "https://" not in call.args[0]


@pytest.mark.parametrize(
    ("second", "third"),
    [
        (FOLLOW.replace("[2,1]", "[2]"), HOLD),
        (FOLLOW.replace("A100", "A100X"), HOLD),
        (FOLLOW.replace("H100", "H200"), HOLD),
        (FOLLOW, FIRST),
        (FOLLOW, FIRST.replace("[1,2]", "[3]")),
        (FOLLOW, FIRST.replace("[1,2]", "[]")),
    ],
)
def test_reject_false_pass(corpus, second, third):
    client = Mock()
    client.generate.side_effect = [FIRST, second, third]
    rows = []
    assert not run.check(run.prepare(corpus), client, rows)
    assert not rows[2]["passed"]
    assert client.generate.call_count == 3


@pytest.mark.parametrize("issue", [RngdError("http_error", 401), "bad-model-text"])
def test_provider_failure_is_safe(corpus, issue):
    client = Mock()
    client.generate.side_effect = [issue]
    rows = []
    assert not run.check(run.prepare(corpus), client, rows)
    assert client.generate.call_count == 1 and rows[0]["http"] == 503
    assert "bad-model-text" not in json.dumps(rows)


def test_preflight_avoids_client_and_files(corpus, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ask"])
    mock = Mock(side_effect=AssertionError)
    monkeypatch.setattr(run, "live_client", mock)
    assert run.main() == 0
    mock.assert_not_called()
    assert not list(corpus.glob("answer-*.json"))
    assert not list(corpus.glob("ask-*"))


def test_cli_report_stores_no_raw_error(corpus, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ask", "--run"])
    client = Mock()
    client.generate.side_effect = ValueError("private-test-token")
    monkeypatch.setattr(run, "live_client", lambda: client)
    assert run.main() == 2
    (path,) = corpus.glob("answer-*.json")
    output = path.read_text(encoding="utf-8")
    assert not json.loads(output)["checks_passed"]
    assert "private-test-token" not in output
    assert "Risk 150" not in output
    assert not list(corpus.glob("ask-*"))
