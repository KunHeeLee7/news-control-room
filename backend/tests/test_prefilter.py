"""앞단 분류기의 적용 범위와 안전장치. 고정 응답만 쓰며 분류 정확도 시험이 아니다."""

import json
import math

import httpx
import pytest
from match_cases import register

from app import news_loop, prefilter
from app.db import Database, time_of
from app.pipeline import NewsWorker, SourceScope
from app.rngd import RngdSettings

T = time_of("2026-11-18T14:00:00Z")
CFG = RngdSettings("https://rngd.test/v1", "dummy-key", "gen", "emb", 3, 5, max_retries=0)
NOTICE = {"us_economy": True, "type": "발표", "topic": "없음", "period": "없음"}
OPINION = NOTICE | {"type": "해설"}
CARD = {
    "title_ko": "미국 관세 변경",
    "summary_ko": "관세가 달라졌습니다.",
    "key_label": "적용 대상",
    "key_value": "반도체",
    "why_ko": "수입 비용이 바뀝니다.",
    "good_ko": "확인 필요",
    "worry_ko": "조건 확인 필요",
    "importance": 4,
    "importance_reason": "여러 기업이 관련됩니다.",
}


@pytest.fixture
def db(tmp_path):
    store = Database(tmp_path / "news.db", demo=True)
    register(store)
    store.source("Agency", "official", "https://example.org/a", 1)
    store.source("News", "news", "https://example.org/n", 15)
    return store


@pytest.fixture
def small(monkeypatch):
    """첫 축이 음수인 제목만 버린다."""
    data = {"version": "t", "embedding_model": "emb", "dimension": 3}
    model = prefilter.Prefilter(data | {"weights": [4, 0, 0], "bias": 0, "threshold": -1})
    monkeypatch.setattr(prefilter, "load", lambda: model)
    return model


class Model:
    """'opinion'이 든 제목은 버릴 벡터를 받고 Gemma도 해설로 본다."""

    def __init__(self, embed_status=200):
        self.embeds, self.asks, self.embed_status = [], [], embed_status

    def send(self, request):
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            self.embeds.append(body["input"])
            if self.embed_status != 200:
                return httpx.Response(self.embed_status)
            rows = [
                {"index": i, "embedding": [-2 if "opinion" in t else 2, 0, 0]}
                for i, t in enumerate(body["input"])
            ]
            return httpx.Response(200, json={"data": rows[::-1]})
        system, user = body["messages"][0]["content"], body["messages"][-1]["content"]
        self.asks.append(user)
        reply = CARD if "title_ko" in system else OPINION if "opinion" in user else NOTICE
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    def worker(self, db, settings=CFG, **kwargs):
        transport = httpx.MockTransport(self.send)
        return NewsWorker(db, settings, company_ids=(), transport=transport, **kwargs)


def add(db, *titles, source=2):
    items = [
        {
            "title": t,
            "publisher": "Paper",
            "url": "https://example.org/" + t.replace(" ", "-"),
            "published_at": T,
            "body": "Trade policy. " * 55 if source == 1 else None,
        }
        for t in titles
    ]
    return db.save_batch(source, items, now=T)["new"]


def states(db):
    with db.transaction() as c:
        return [r[0] for r in c.execute("SELECT state FROM articles ORDER BY id")]


def test_record_mode_keeps_every_decision_with_the_model(db, small, monkeypatch):
    monkeypatch.delenv("NEWS_PREFILTER", raising=False)
    monkeypatch.setattr(prefilter, "dotenv_values", lambda *a, **k: {})
    model = Model()
    add(db, "opinion one", "tariff two")
    results = [model.worker(db).run_once(now=T) for _ in range(2)]
    assert [r["state"] for r in results] == ["excluded", "done"]
    assert results[0]["kind"] == "해설"
    assert results[0]["prefilter"] == {
        "version": "t",
        "score": round(1 / (1 + math.exp(4)), 4),
        "drop": True,
        "model_kept": False,
    }
    assert results[1]["prefilter"]["drop"] is False and results[1]["prefilter"]["model_kept"] is True
    # 두 제목을 한 번에 묻고, 작업자를 새로 만들어도 다시 묻지 않는다.
    assert len(model.embeds) == 1 and sorted(model.embeds[0]) == ["opinion one\n", "tariff two\n"]
    assert len(model.asks) == 3


def test_filter_mode_skips_the_model_except_for_audits(db, small, monkeypatch):
    monkeypatch.setenv("NEWS_PREFILTER", "filter")
    model = Model()
    add(db, *(f"opinion {i}" for i in range(20)))
    results = [model.worker(db).run_once(now=T) for _ in range(20)]
    asked = [r["article_id"] for r in results if r["kind"] != "prefilter"]
    assert asked == [20] and len(model.asks) == 1
    assert states(db) == ["excluded"] * 20
    assert len(model.embeds) == 2  # 16개와 4개


def test_official_releases_and_filings_never_reach_the_prefilter(db, small, monkeypatch):
    monkeypatch.setenv("NEWS_PREFILTER", "filter")
    model = Model()
    add(db, "opinion of the agency", source=1)
    result = model.worker(db, sources={1: SourceScope("US", "FED")}).run_once(now=T)
    assert result["kind"] == "해설" and "prefilter" not in result
    assert not model.embeds and len(model.asks) == 1
    job = {"kind": "news", "title": "opinion"}
    assert model.worker(db)._prefilter(job, "chip") is None


@pytest.mark.parametrize("status", [500, 401, 429])
def test_embedding_failure_falls_back_to_the_model(db, small, monkeypatch, status):
    monkeypatch.setenv("NEWS_PREFILTER", "filter")
    model = Model(embed_status=status)
    add(db, "opinion one")
    result = model.worker(db).run_once(now=T)
    assert result["state"] == "excluded" and result["kind"] == "해설" and "prefilter" not in result
    assert len(model.asks) == 1


def test_off_and_other_embedding_models_send_nothing(db, small, monkeypatch):
    monkeypatch.setenv("NEWS_PREFILTER", "off")
    model = Model()
    add(db, "opinion one", "opinion two")
    model.worker(db).run_once(now=T)
    monkeypatch.setenv("NEWS_PREFILTER", "filter")
    small.embedding_model = "another"
    model.worker(db).run_once(now=T)
    assert not model.embeds and len(model.asks) == 2


def test_unknown_mode_is_rejected(monkeypatch):
    monkeypatch.setenv("NEWS_PREFILTER", "fliter")
    with pytest.raises(ValueError, match="NEWS_PREFILTER"):
        prefilter.mode()


def test_shipped_weights_match_the_service_model():
    model = prefilter.load()
    assert (model.embedding_model, model.dimension) == (news_loop.MODEL, news_loop.DIM)
    assert len(model.weights) == 4096 and any(model.weights)
    broken = json.loads(prefilter.WEIGHTS.read_text(encoding="utf-8")) | {"weights": [1.0]}
    with pytest.raises(ValueError, match="Damaged"):
        prefilter.Prefilter(broken)


def test_cache_stays_bounded(db, small, monkeypatch):
    monkeypatch.setattr(prefilter, "KEEP", 3)
    monkeypatch.setenv("NEWS_PREFILTER", "record")
    model = Model()
    for i in range(6):
        add(db, f"opinion {i}")
        model.worker(db).run_once(now=T)
    assert len(small._scores) == 3


@pytest.mark.parametrize("mode, stop", [("record", "budget"), ("off", "idle")])
def test_worker_leaves_room_for_the_extra_embedding(db, small, monkeypatch, mode, stop):
    monkeypatch.setenv("NEWS_PREFILTER", mode)
    with db.transaction() as c:
        company = c.execute("SELECT company_id FROM companies ORDER BY 1").fetchone()[0]
    # 기사 한 건 10회와 기업 판정 2회. 언론 기사는 임베딩 1회가 더 필요하다.
    meter = news_loop.Meter(CFG, db, 12, httpx.MockTransport(Model().send))
    assert news_loop.cycle(db, None, meter, None, (company,), jobs=1, now=T)["stop"] == stop
