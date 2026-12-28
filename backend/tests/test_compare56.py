"""No network. Test the same judge used by the paired inference and the worker."""

import hashlib
import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from test_live55 import CFG

from app import compare56 as comp
from app import eval56, matches
from app.demo_matches import CANDIDATE, EVENT, REPLY
from app.rngd import RngdError

PILOT = tuple(eval56.pilot_events())
PARTS = tuple(replace(CANDIDATE, part_id=f"business-{i}") for i in range(5)) + (
    replace(CANDIDATE, part_id="business-78", text="employee development"),
)


@pytest.mark.parametrize("version", [6, 7])
@pytest.mark.parametrize(
    "relation,code",
    [(None, "model_abstained"), ("direct", "missing_citation"), ("indirect", "missing_citation")],
)
def test_safe_diagnostic(version, relation, code):
    client = Mock()
    client.generate.return_value = json.dumps(
        REPLY
        | {"relation": relation, "candidate_numbers": [], "reason_ko": "노출하면 안 되는 미검증 내용"}
    )
    result = comp.trial(client, EVENT, PARTS[:5], version)
    assert result["state"] == "held" and result["hold"] == code and result["failure"] is None
    assert result["references"] == [] and result["reason"] is result["unknown"] is None
    assert "미검증" not in str(result)


@pytest.mark.parametrize("relation,numbers", [(None, [1]), ("direct", [6]), ("unrelated", [1])])
def test_wrong_citations_still_fail(relation, numbers):
    client = Mock()
    client.generate.return_value = json.dumps(
        REPLY | {"relation": relation, "candidate_numbers": numbers}
    )
    result = comp.trial(client, EVENT, PARTS[:5], 7)
    assert result["state"] == "failed" and result["hold"] is None and result["failure"]


@pytest.mark.parametrize(
    "updates,parts,code",
    [
        ({"article_id": None}, PARTS, "missing_event_source"),
        ({"published_at": "invalid"}, PARTS, "invalid_event_time"),
        ({}, (), "no_candidates"),
        ({}, PARTS[:1] * 2, "invalid_candidates"),
    ],
)
def test_skip_generation(updates, parts, code):
    client = Mock()
    row = comp.trial(client, EVENT.model_copy(update=updates), parts, 7)
    assert row["hold"] == code
    client.generate.assert_not_called()


def test_default_judge_uses_verified_prompt():
    generate = Mock(return_value=json.dumps(REPLY))
    hits = (CANDIDATE,)
    result = matches.judge(EVENT, lookup=lambda **_: hits, generate=generate)
    assert result.state == "done"
    assert matches.PROMPT_VERSION == 7
    generate.assert_called_once_with(matches._prompt(EVENT, hits, 7))


def test_previous_prompt_and_input_unchanged():
    for _, event in comp.controls(PILOT):
        old, new = (matches._prompt(event, PARTS, v).split("\n", 1) for v in comp.VERSIONS)
        assert hashlib.sha256((old[0] + "\n").encode()).hexdigest() == (
            "4b944517e4851a123159133389952b0df36acaaa14e4aac3cde8ef3ff05450f2"
        )
        assert old[1] == new[1] and old[0] != new[0]
        assert "엔비디아" not in new[0] and "GeForce" not in new[0]
        assert "expected" not in new[1] and "business-78" not in new[1]
    with pytest.raises(ValueError):
        matches._prompt(EVENT, PARTS, 8)


class Fake:
    def __init__(self):
        self.ids, self.calls = [], []

    def record(self, task):
        self.ids.append(str(len(self.ids)))
        self.calls.append({"request_id": self.ids[-1], "task": task, "outcome": "ok"})

    def embed(self, _):
        self.record("embed")
        return [1.0]

    def generate(self, _):
        self.record("generate")
        return json.dumps(REPLY)

    def receipts(self):
        return self.calls.copy()


def test_pair_order_and_shared_evidence():
    client, index, report = Fake(), Mock(), {}
    index.search.return_value = PARTS[:5]
    comp.exercise(index, client, PARTS, PILOT, report, lambda: None)
    assert report["finished"] and len(report["calls"]) == 20
    assert index.search.call_count == 6 and len(report["rows"]) == 7
    for i, row in enumerate(report["rows"]):
        a, b = row["trials"]
        assert [a["version"], b["version"]] == ([7, 6] if i % 2 else [6, 7])
        assert a["payload_sha256"] == b["payload_sha256"]
    assert report["rows"][-1]["candidates"] == ["business-78"]


def test_transport_stops_and_keeps_trace():
    client, index, report = Fake(), Mock(), {}
    index.search.return_value = PARTS[:5]
    client.generate = Mock(side_effect=RngdError("run_limit"))
    with pytest.raises(comp.live55.CheckFailed, match="generation_error"):
        comp.exercise(index, client, PARTS, PILOT, report, lambda: None)
    assert len(report["calls"]) == 1 and "finished" not in report
    assert report["rows"][0]["trials"][0]["failure"] == "generation_error"


def test_bounded_run(tmp_path):
    client = comp.ComparisonClient(CFG, eval56.Database(tmp_path / "test.sqlite3"))
    assert client.limit == 20 and client.settings.max_retries == 0
    client.ids = ["taken"] * 20
    with pytest.raises(RngdError, match="run_limit"):
        client.generate("blocked")
    with pytest.raises(comp.live55.CheckFailed):
        comp.negative(PARTS[:5])
