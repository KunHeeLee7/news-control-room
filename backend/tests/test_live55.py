"""No external requests, credentials or existing user data required."""

import hashlib
import json
from contextlib import closing

import httpx
import pytest

from app import company_knowledge as ck
from app import live55 as run
from app.db import Database
from app.rngd import RngdError, RngdSettings

DOC = (
    """<pre>October 25, 2023
[FR Doc No: 2023-23055]
RIN 0694-AI94
Implementation of Additional Export Controls: Test Corrections
AGENCY: Bureau of Industry and Security, Department of Commerce.
SUMMARY: Background. This Advanced Computing/Example covers advanced computing and China.
"""
    + "Export rules. " * 55
    + """
DATES: Testing.
[FR Doc. 2023-23055 Filed 10-18-23; 8:45 am]</pre>"""
)
CFG = RngdSettings("https://rngd.test/v1", "test-only-secret", "gen", "emb", 3, 10)
LABEL = {"us_economy": True, "topic": "없음", "period": "없음", "type": "발표"}
CARD = {
    "title_ko": "미국 첨단 반도체 수출 통제 변경",
    "summary_ko": "중국 수출 기준을 바꿨습니다.",
    "importance": 4,
    "key_label": "수출",
    "key_value": "반도체",
    "why_ko": "수출 조건 변경",
    "good_ko": "확인 필요",
    "worry_ko": "수출 제한",
    "importance_reason": "산업 영향",
}
JUDGE = {
    "relation": "indirect",
    "candidate_numbers": [1],
    "reason_ko": "수출과 관련됩니다.",
    "unknown_ko": "실제 영향은 확인되지 않습니다.",
}
ANSWER = {"answer": "발표와 공시에서 수출 통제 관련 내용을 확인할 수 있습니다.", "citations": [1, 2]}


def source(doc=DOC, status=200):
    def send(request):
        assert str(request.url) == run.URL and "authorization" not in request.headers
        return httpx.Response(status, text=doc, headers={"content-type": "text/html"})

    return run.collect(httpx.MockTransport(send))


@pytest.mark.parametrize("old", ["10-18-23", "2023-23055", "AGENCY:", "SUMMARY:", "China"])
def test_identity_and_sections(old):
    with pytest.raises(run.CheckFailed):
        source(DOC.replace(old, "wrong"))


def test_redirect_rejected():
    with pytest.raises(run.CheckFailed, match="source_http_302"):
        source(status=302)


def model(ledger, replies):
    def send(request):
        value = replies.pop(0)
        if request.url.path.endswith("/embeddings"):
            assert value == "embed"
            return httpx.Response(200, json={"data": [{"embedding": [1, 0, 0]}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(value)}}]})

    return run.MeasuredClient(CFG, ledger, httpx.MockTransport(send))


@pytest.fixture
def experiment(tmp_path, monkeypatch):
    data = ck._encode((("Item 1", "Company"), *(("Item 1A", f"Export risk {n}") for n in range(5))))
    digest = hashlib.sha256(data).hexdigest()
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({"snapshot_sha256": digest}))
    monkeypatch.setattr(ck, "LAYOUT", layout)
    monkeypatch.setattr(ck, "DEMO_PATH", tmp_path / "nvda.sqlite3")
    folder = tmp_path / "nvda.sqlite3.filings"
    folder.mkdir()
    (folder / (digest + ".json")).write_bytes(data)
    db = Database(tmp_path / "trial.sqlite3", demo=True)
    run.register(db)
    with closing(run.ObservedIndex(db, model="emb", dimension=3)) as index:
        index.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=lambda _: [1, 0, 0])
        yield db, index, Database(tmp_path / "ledger.sqlite3")


@pytest.mark.parametrize("corrections", [False, True])
def test_full_run_and_receipts(experiment, corrections):
    db, index, ledger = experiment
    replies = ([{}, LABEL, {}, CARD] if corrections else [LABEL, CARD]) + [
        "embed",
        JUDGE,
        ANSWER,
        ANSWER,
    ]
    client = model(ledger, replies)
    article = source()
    assert article["published_at"] == run.FILED and "Background" not in article["body"]
    report = {}
    run.exercise(db, index, article, client, report)
    assert not replies
    assert len(client.receipts()) == (8 if corrections else 6)
    assert all(r["outcome"] == "ok" for r in client.receipts())
    assert report["replay"]["extra_calls"] == 0 and all(report["missing"].values())
    assert [q["history"] for q in report["questions"]] == [0, 1]
    assert CFG.api_key not in json.dumps(report)
    with db.transaction() as c:
        assert c.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM company_documents").fetchone()[0] == 1
    if corrections:
        with pytest.raises(RngdError, match="run_limit"):
            client.generate("limit")


def test_rejected_card_never_counts_as_a_success(experiment):
    db, index, ledger = experiment
    client = model(ledger, [LABEL, {}, {}])
    report = {}
    with pytest.raises(run.CheckFailed, match="processing"):
        run.exercise(db, index, source(), client, report)
    assert report["saved"]["reason"] == "invalid_card"
    assert len(client.ids) == 3


def test_one_citation_is_not_a_pass(experiment):
    db, index, ledger = experiment
    client = model(ledger, [LABEL, CARD, "embed", JUDGE, ANSWER, ANSWER | {"citations": [1]}])
    report = {}
    with pytest.raises(run.CheckFailed, match="question_2"):
        run.exercise(db, index, source(), client, report)
    assert report["questions"][1]["status"] == "insufficient_evidence"
