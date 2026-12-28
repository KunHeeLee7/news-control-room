import hashlib
import json
import sys

import httpx
import pytest
from test_pipeline import CARD, CFG, LABEL, Stub

from app import card_trial
from app.db import Database
from app.news_loop import Meter


@pytest.fixture
def sample(tmp_path, monkeypatch):
    db = Database(tmp_path / "input.db", demo=True)
    source = db.source("Sample", "official", card_trial.URL, 15)
    item = {
        "publisher": card_trial.PUBLISHER,
        "published_at": card_trial.PUBLISHED,
        "title": "Inventory test",
        "body": "Stock is above its five-year average.",
        "url": card_trial.URL,
    }
    digest = hashlib.sha256((item["title"] + "\n" + item["body"]).encode()).hexdigest()
    monkeypatch.setattr(card_trial, "DIGEST", digest)
    db.save_batch(source, [item])
    return db


def test_changed_input_blocked_before_network(sample):
    with sample.transaction(True) as c:
        c.execute("update articles set body_text='changed'")
    with pytest.raises(ValueError, match="sample_changed"):
        card_trial.read_sample(sample.path)


@pytest.mark.parametrize("mode", ["first", "corrected", "reject", "offline"])
def test_trial_does_not_publish_to_source(sample, tmp_path, monkeypatch, mode):
    stub = Stub()
    valid = dict(CARD, summary_ko="재고가 5년 평균보다 높다.")
    wrong = dict(CARD, summary_ko="재고가 6년 평균보다 높다.")
    stub.replies = {
        "first": [LABEL, valid],
        "corrected": [LABEL, wrong, valid],
        "reject": [LABEL, wrong, wrong],
        "offline": [503],
    }[mode]
    count = len(stub.replies)
    ledger = Database(tmp_path / "ledger.db", demo=True)
    meter = Meter(CFG, ledger, 4, httpx.MockTransport(stub.send), purpose="auto")
    monkeypatch.setattr(card_trial, "Meter", lambda *a, **kw: meter)
    monkeypatch.setattr(card_trial, "LIVE", ledger.path)
    monkeypatch.setattr(card_trial, "Database", lambda path, **kw: Database(path, demo=True))
    monkeypatch.setattr(card_trial, "live_settings", lambda: CFG)
    monkeypatch.setattr(card_trial, "GENERATOR", CFG.model)
    monkeypatch.setattr(sys, "argv", ["trial", "--source", str(sample.path), "--live"])
    ok = mode in ("first", "corrected")
    assert card_trial.main() == (0 if ok else 1)
    output = next((tmp_path / "card-trial-i5").glob("*.json")).read_text(encoding="utf8")
    report = json.loads(output)
    assert report["checked"] == ok and report["integrity"]
    assert report["events"] == report["versions"] == int(ok)
    assert len(report["calls"]) == count and not stub.replies
    assert all(s not in str(report) for s in ["재고", "Stock", CFG.api_key, card_trial.URL])
    with sample.transaction() as c:
        assert tuple(c.execute("select state, tries from articles").fetchone()) == ("pending", 0)
        assert not c.execute("select 1 from events").fetchone()
        assert not c.execute("select 1 from model_calls").fetchone()
