"""Offline tests. No project key, network, production files or real success claims."""

import json
from contextlib import closing
from dataclasses import replace
from unittest.mock import Mock

import httpx
import pytest
from match_cases import make_db

from app import rngd_experiment as run
from app.company_knowledge import load_version
from app.db import Database
from app.demo_matches import EVENT, REPLY
from app.filing_index import FilingIndex, IndexUnavailable
from app.rngd import RngdClient, RngdError, RngdSettings


@pytest.fixture
def ledger(tmp_path):
    return Database(tmp_path / "calls.sqlite3")


def client(ledger, handler, limit=10):
    settings = RngdSettings(
        "https://example.test/v1", "test-secret", "gen", "embed", 2, 2, daily_limit=limit, max_retries=0
    )
    return RngdClient(settings, db=ledger, transport=httpx.MockTransport(handler))


def calls(ledger):
    with ledger.transaction() as c:
        return [tuple(r) for r in c.execute("SELECT task, outcome FROM model_calls ORDER BY id")]


def test_batch_uses_one_reservation_and_response_indices(ledger):
    def handle(request):
        assert json.loads(request.content) == {"input": ["first", "second"], "model": "embed"}
        return httpx.Response(
            200, json={"data": [{"index": 1, "embedding": [1, 2]}, {"index": 0, "embedding": [3, 4]}]}
        )

    c = client(ledger, handle, limit=1)
    assert c.embed_batch(["first", "second"]) == [[3, 4], [1, 2]]
    with pytest.raises(RngdError, match="quota_exhausted"):
        c.embed_batch(["first", "second"])
    assert calls(ledger) == [("embed", "ok")]


@pytest.mark.parametrize("bad", [[], [" "], ["ok", 2], "text", ["x"] * 33, ["ok", "test-secret"]])
def test_no_send_for_unsafe_inputs(ledger, bad):
    handler = Mock()
    with pytest.raises(RngdError):
        client(ledger, handler).embed_batch(bad)
    assert calls(ledger) == []
    handler.assert_not_called()


@pytest.mark.parametrize(
    "row",
    [
        None,
        {},
        {"embedding": [1, 1]},
        {"index": 0, "embedding": [1, 1]},
        {"index": True, "embedding": [1, 1]},
        {"index": -1, "embedding": [1, 1]},
        {"index": 2, "embedding": [1, 1]},
        {"index": 1, "embedding": [1]},
        {"index": 1, "embedding": [False, 1]},
        {"index": 1, "embedding": [0, 0]},
    ],
)
def test_bad_batch_records_error(ledger, row):
    data = [{"index": 0, "embedding": [1, 0]}]
    if row is not None:
        data.append(row)
    with pytest.raises(RngdError):
        client(ledger, lambda req: httpx.Response(200, json={"data": data})).embed_batch(["a", "b"])
    assert calls(ledger) == [("embed", "error")]


def setup_index(tmp_path):
    db = make_db(tmp_path)
    parts = load_version(db, 1, company_id="chip", document_id="report")
    event = EVENT.model_copy(update={"company_id": "chip", "ticker": "CHIP"})
    return lambda: FilingIndex(db, model="demo", dimension=2), parts, event


def test_resume_reopen_search_and_judge(tmp_path, monkeypatch):
    factory, parts, event = setup_index(tmp_path)
    monkeypatch.setattr(run, "BATCH", 1)
    monkeypatch.setattr(run, "TARGET", "risk-01")
    ai = Mock()
    ai.embed_batch.side_effect = [[[1, 0]], RngdError("timeout")]
    stopped = {}
    with pytest.raises(RngdError, match="timeout"):
        run.experiment(factory, parts, event, ai, stopped)
    assert stopped["requests"][-1]["status"] == "timeout"
    ai.generate.assert_not_called()
    ai.embed.assert_not_called()
    with closing(factory()) as idx, pytest.raises(IndexUnavailable):
        idx.search([0, 1], company_id="chip", event_at=event.published_at)
    offline = {}
    run.experiment(factory, parts, event, None, offline)
    assert offline["before"]["verified"] == 1 and offline["before"]["next"] == "risk-01"
    assert not offline["requests"]
    ai.embed_batch.side_effect = [[[0, 1]]]
    ai.embed.return_value = [0, 1]
    ai.generate.return_value = json.dumps(REPLY)
    report = {}
    run.experiment(factory, parts, event, ai, report)
    assert ai.embed_batch.call_args.args[0] == [parts[1].text]
    ai.embed.assert_called_once_with(event.title_ko + " " + event.summary_ko)
    assert report["added"] == 1 and report["reopened"]["remaining"] == 0
    assert report["after_search"] == 2 and report["target_rank"] == 1
    assert report["expected_relation"] and report["review_required"]
    assert report["judgment"]["evidence_pairs"][0]["part_id"] == "risk-01"
    assert [r["task"] for r in report["requests"]] == ["paragraphs", "query", "generate"]
    assert parts[1].text not in json.dumps(report)
    ai.generate.return_value = "untrusted non-json"
    again = {}
    run.experiment(factory, parts, event, ai, again)
    assert again["added"] == 0 and again["judgment"]["state"] == "failed"
    assert again["rejection_code"] == "invalid_json"
    assert not again["expected_relation"] and "untrusted" not in json.dumps(again)


def test_invalid_batch_never_writes_partial_vectors(tmp_path):
    factory, parts, event = setup_index(tmp_path)
    ai = Mock()
    ai.embed_batch.return_value = [[1, 0], [0, 0]]
    with pytest.raises(ValueError):
        run.experiment(factory, parts, event, ai, {})
    with closing(factory()) as idx:
        assert idx.collection.count() == 0
    ai.generate.assert_not_called()


def test_inspection_rejects_unexpected_document(tmp_path):
    factory, parts, _event = setup_index(tmp_path)
    with closing(factory()) as idx:
        idx.index_version("chip", "report", 1, embed=lambda _: [1, 0])
        with pytest.raises(ValueError, match="Unexpected"):
            run.inspect_index(idx, [replace(parts[0], text="changed"), parts[1]])


def test_explicit_ephemeral_key_no_file_or_env(monkeypatch, tmp_path):
    from test_rngd import SAMPLE

    from app import rngd

    path = tmp_path / "settings"
    clean = SAMPLE | {"RNGD_API_KEY": ""}
    for name in clean:
        monkeypatch.delenv(name, raising=False)
    original = "".join(f"{k}={v}\n" for k, v in clean.items())
    path.write_text(original, encoding="utf8")
    monkeypatch.setattr(rngd, "ENV_FILE", path)
    settings = RngdSettings.load(api_key="test-only-credential")
    assert "test-only-credential" not in repr(settings)
    assert path.read_text("utf8") == original
    with pytest.raises(RngdError, match="missing_RNGD_API_KEY"):
        RngdSettings.load()


def test_rejects_another_endpoint_before_inference(monkeypatch):
    monkeypatch.setattr(
        run.RngdSettings,
        "load",
        lambda: RngdSettings(
            "https://example.test/v1", "test-secret", run.GENERATOR, run.MODEL, run.DIM, 30
        ),
    )
    with pytest.raises(ValueError, match="Unexpected endpoint"):
        run.live_client()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("```json" + json.dumps(REPLY) + "```", "markdown_fence"),
        ('{"a":1,"a":2}', "duplicate_field_or_json_limit"),
        (json.dumps(REPLY | {"private-field": "untrusted"}), "invalid_schema"),
        (json.dumps(REPLY | {"reason_ko": "https://example.org"}), "invalid_reason_ko"),
        (json.dumps(REPLY | {"candidate_numbers": ["1"]}), "invalid_candidate_numbers"),
        (json.dumps(REPLY | {"candidate_numbers": [2]}), "duplicate_or_unknown_candidate"),
        (json.dumps(REPLY | {"relation": "unrelated"}), "unexpected_citation"),
    ],
)
def test_rejection_codes_omit_provider_content(raw, expected):
    from app.demo_matches import CANDIDATE
    from app.matches import judge

    codes = []
    result = judge(
        EVENT, lookup=lambda **_: [CANDIDATE], generate=lambda _: raw, on_rejection=codes.append
    )
    assert result.state == "failed" and not result.evidence_pairs
    assert codes == [expected]


def test_fixed_cases_only_change_event_details():
    direct, indirect, _other = run.CASES
    assert indirect.event == EVENT
    assert [c.expected for c in run.CASES] == ["direct", "indirect", "unrelated"]
    assert [c.target for c in run.CASES] == ["risk-151", "risk-151", None]
    assert (
        len({c.event.article_id for c in run.CASES}) == len({c.event.event_id for c in run.CASES}) == 3
    )
    assert {c.event.published_at for c in run.CASES} == {EVENT.published_at}
    for case in run.CASES:
        text = case.event.title_ko + case.event.summary_ko
        assert ("엔비디아" in text) == (case is direct)
        assert case.event.ticker == EVENT.ticker and case.event.company_id == EVENT.company_id
        assert EVENT.ticker not in text and run.TARGET not in text


@pytest.fixture
def ready(tmp_path, monkeypatch):
    factory, parts, _event = setup_index(tmp_path)
    with closing(factory()) as index:
        index.index_version(
            "chip", "report", 1, embed=lambda text: [0, 1] if text == parts[1].text else [1, 0]
        )
    monkeypatch.setattr(
        run,
        "CASES",
        tuple(
            run.Case(
                case.event.model_copy(update={"company_id": "chip", "ticker": "CHIP"}),
                case.expected,
                "risk-01" if case.target else None,
            )
            for case in run.CASES
        ),
    )
    ai = Mock()
    ai.embed.return_value = [0, 1]
    return factory, parts, ai


def response(label, numbers):
    return json.dumps(REPLY | {"relation": label, "candidate_numbers": numbers})


def test_suite_no_calls_in_preview_or_partial_index(tmp_path, ready):
    factory, parts, ai = ready
    out = {}
    run.suite(factory, parts, None, out)
    assert out["before"]["verified"] == 2 and "passed" not in out
    assert len(out["cases"]) == 3 and all(not row["requests"] for row in out["cases"])

    def empty():
        return FilingIndex(make_db(tmp_path / "empty"), model="demo", dimension=2)

    with pytest.raises(RuntimeError, match="Complete"):
        run.suite(empty, parts, ai, {})
    assert not ai.mock_calls


def test_suite_uses_same_instructions_and_keeps_answers_private(ready):
    factory, parts, ai = ready
    ai.generate.side_effect = [
        response("direct", [1]),
        response("indirect", [1]),
        response("unrelated", []),
    ]
    out = {}
    run.suite(factory, parts, ai, out)
    assert out["passed"] and out["prompt_version"] == run.PROMPT_VERSION == 7
    assert "공시 당시로 시작" in ai.generate.call_args_list[1].args[0]
    assert ai.embed.call_count == ai.generate.call_count == 3
    ai.embed_batch.assert_not_called()
    instructions = set()
    for i, case in enumerate(run.CASES):
        row = out["cases"][i]
        assert row["after_search"] == 2 and row["passed"]
        assert [r["task"] for r in row["requests"]] == ["query", "generate"]
        assert ai.embed.call_args_list[i].args == (case.event.title_ko + " " + case.event.summary_ko,)
        prompt = ai.generate.call_args_list[i].args[0]
        instruction, data = prompt.split("\n", 1)
        instructions.add(instruction)
        assert "title_ko와 summary_ko만" in instruction and "당사자" in instruction
        assert row["prompt_version"] == out["prompt_version"]
        assert "뉴스와 공시의 역할을 나누세요" in instruction
        assert "단지 자료가 부족" in instruction
        assert set(json.loads(data)) == {"ticker", "event_at", "title_ko", "summary_ko", "candidates"}
        assert all(
            x not in prompt for x in ("expected_label", "risk-01", "risk-151", case.event.event_id)
        )
        assert row["target_cited"] == (i != 2)
        assert row["judgment"]["relation"] == case.expected
    assert len(instructions) == 1
    assert parts[1].text not in json.dumps(out)


@pytest.mark.parametrize(
    ("bad", "state", "label"),
    [
        (response("direct", [1]), "done", "direct"),
        (response("indirect", [2]), "done", "indirect"),
        (response(None, []), "held", None),
        ("untrusted payload", "failed", None),
    ],
)
def test_suite_keeps_wrong_label_missing_citation_and_abstentions(ready, bad, state, label):
    factory, parts, ai = ready
    ai.generate.side_effect = [response("direct", [1]), bad, response("unrelated", [])]
    out = {}
    run.suite(factory, parts, ai, out)
    assert not out["passed"] and [r["passed"] for r in out["cases"]] == [True, False, True]
    b = out["cases"][1]
    assert b["judgment"]["state"] == state and b["judgment"]["relation"] == label
    assert "untrusted payload" not in json.dumps(out)


def test_suite_stops_after_provider_failure(ready):
    factory, parts, ai = ready
    ai.generate.side_effect = RngdError("http_error", 401)
    out = {}
    run.suite(factory, parts, ai, out)
    assert out["error"] == "http_error" and "passed" not in out
    assert len(out["cases"]) == 1 and out["cases"][0]["requests"][-1]["http"] == 401
    assert ai.embed.call_count == ai.generate.call_count == 1


@pytest.mark.parametrize("fence", ["```json", "```JSON", "```"])
def test_only_strip_complete_json_fence(ready, fence):
    factory, parts, ai = ready
    ai.generate.side_effect = [
        f" {fence}\r\n{response(label, numbers)}\r\n``` "
        for label, numbers in [("direct", [1]), ("indirect", [1]), ("unrelated", [])]
    ]
    out = {}
    run.suite(factory, parts, ai, out)
    assert out["passed"] and all(row["json_fence"] for row in out["cases"])
    assert [row["judgment"]["relation"] for row in out["cases"]] == ["direct", "indirect", "unrelated"]


@pytest.mark.parametrize(
    "raw",
    [
        "intro\n```json\n" + json.dumps(REPLY) + "\n```",
        "```json\n" + json.dumps(REPLY) + "\n```\nextra",
        "```python\n" + json.dumps(REPLY) + "\n```",
        "```json\n" + json.dumps(REPLY),
        ("```json\n" + json.dumps(REPLY) + "\n```\n") * 2,
        "```json\n" + json.dumps(REPLY) + json.dumps(REPLY) + "\n```",
        "```json\n" + json.dumps(REPLY)[:-1] + ',"relation":"direct"}' + "\n```",
        "```json\n" + response("indirect", [2]) + "\n```",
        "```json\n" + response("unrelated", [1]) + "\n```",
        "```json\n" + json.dumps(REPLY | {"reason_ko": "https://example.org"}) + "\n```",
        "```json\n" + " " * 16384 + json.dumps(REPLY) + "\n```",
    ],
)
def test_fenced_answer_cannot_bypass_existing_checks(raw):
    from app.demo_matches import CANDIDATE
    from app.matches import judge

    result = judge(EVENT, lookup=lambda **_: [CANDIDATE], generate=lambda _: raw)
    assert result.state == "failed" and not result.evidence_pairs


@pytest.mark.parametrize(
    ("value", "code"),
    [
        (None, "null"),
        ([], "wrong_type"),
        (" ", "empty"),
        ("PRIVATE", "invalid_prose"),
        ("가" * 501, "too_long"),
    ],
)
def test_invalid_unknown_reports_diagnostics_only(ready, value, code):
    factory, parts, ai = ready
    ai.generate.return_value = json.dumps(REPLY | {"unknown_ko": value})
    out = {}
    run.suite(factory, parts, ai, out)
    assert not out["passed"]
    for row in out["cases"]:
        assert row["rejection_code"] == "invalid_unknown_ko"
        assert row["diagnostic"] == {
            "unverified_label": "indirect",
            "unverified_numbers": [1],
            "reason_ko": "valid",
            "unknown_ko": code,
        }
        assert row["judgment"]["state"] == "failed" and row["judgment"]["relation"] is None
        assert not row["passed"] and not row["judgment"]["evidence_pairs"]
    assert "PRIVATE" not in json.dumps(out)
    assert "null은 relation만" in ai.generate.call_args.args[0]


def test_untrusted_rejected_fields_are_not_returned(ready):
    factory, parts, ai = ready
    ai.generate.return_value = json.dumps(
        {"relation": "PRIVATE", "candidate_numbers": [True, 9000], "reason_ko": {"unknown": "PRIVATE"}}
    )
    out = {}
    run.suite(factory, parts, ai, out)
    assert all(
        row["diagnostic"] == {"reason_ko": "wrong_type", "unknown_ko": "missing"} for row in out["cases"]
    )
    assert "PRIVATE" not in json.dumps(out)
