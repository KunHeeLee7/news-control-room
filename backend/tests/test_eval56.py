"""Offline checks for synthetic pilots, isolated from the two human review tables."""

import json
from unittest.mock import Mock

import pytest
from test_live55 import CFG

from app import eval56 as ev
from app.db import Database
from app.rngd import RngdError


@pytest.mark.parametrize(
    "word,expected",
    [("enVidia", False), ("엔비디아가", True), ("nvda", True), ("NVDAA", False), ("nvidia", True)],
)
def test_names(word, expected):
    assert ev.named(word, ("NVIDIA", "NVDA", "엔비디아")) is expected


def test_input_does_not_expose_labels():
    event = ev.matches.MatchInput(
        event_id="secret-id",
        revision=1,
        company_id="nvda",
        ticker="NVDA",
        article_id=1,
        published_at=ev.AT,
        title_ko="뉴스",
        summary_ko="요약",
    )
    model = Mock()
    model.generate_json.return_value = {"relation": None}
    assert ev.no_filing(model, event) == {"prediction": "held"}
    data = json.loads(model.generate_json.call_args.args[1])
    assert set(data) == {"ticker", "title_ko", "published_at", "summary_ko"}
    model.generate_json.return_value = {"relation": "unknown"}
    with pytest.raises(ValueError):
        ev.no_filing(model, event)


@pytest.mark.parametrize(
    "n,match,expected,count",
    [(0, "후속", ["retail", 2], 2), (1, "신규", ["created", 1], 3), (2, "중복", ["retail", 1], 2)],
)
@pytest.mark.parametrize("arm", ["sqlite", "vector"])
def test_event_storage(tmp_path, n, match, expected, count, arm):
    model = Mock()
    model.embed_batch.side_effect = lambda texts: [
        [1.0, 0.0] if "소매" in t else [0.0, 1.0] for t in texts
    ]
    model.embed.return_value = [1.0, 0.0]
    model.generate_json.return_value = {"event": 1 if match != "신규" else 0, "relation": match}
    row = ev.event_arm(tmp_path / "case.sqlite3", model, ev.EVENTS[n], arm)
    assert row["saved"] == expected and row["card_count"] == count
    assert row["relation"] == match
    if n != 1:
        assert row["target"] == ("retail", 1)
    assert model.embed.call_count == int(arm == "vector")


def test_limit_and_isolation(tmp_path):
    db = Database(tmp_path / "ledger.sqlite3")
    with pytest.raises(ev.live55.CheckFailed):
        ev.prepare(db, ev.EVENTS[0])
    client = ev.PilotClient(CFG, db)
    assert (
        ev.live55.MeasuredClient.limit == 8 and client.limit == 27 and client.settings.max_retries == 0
    )
    client.ids = ["previous"] * 27
    with pytest.raises(RngdError, match="run_limit"):
        client.generate("no network")
