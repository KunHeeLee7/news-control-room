"""Version 11 regression cases. No access to the project key."""

import json
from contextlib import contextmanager
from dataclasses import replace

import pytest

from app import quality
from app.demo_matches import CANDIDATE, EVENT, REPLY
from app.matches import judge
from app.quality_trial import TrialMeter
from app.rngd import RngdError
from app.sec_annual import Problem


class Article:
    def __init__(self, text):
        self.text = text

    @contextmanager
    def transaction(self):
        yield self

    def execute(self, sql, args):
        assert "v.revision=?" in sql and "source_kind='official'" in sql
        assert args == (EVENT.article_id, EVENT.event_id, EVENT.revision)
        return self

    def fetchone(self):
        return (self.text,)


@pytest.mark.parametrize(
    "body",
    [
        "Metadata",
        "Meta-analysis",
        "Meta analysis",
        "meta",
        "Meta <https://example.org>",
        "test@Meta.com",
    ],
)
def test_alias_false_hits(body):
    event = EVENT.model_copy(update={"ticker": "META"})
    assert quality.enrich(Article(body), event).official_context is None


def test_alias_preserves_original_passage():
    event = EVENT.model_copy(update={"ticker": "META"})
    line = "The founding partners include Meta, Microsoft and NVIDIA."
    db = Article("Meta-analysis.\n" + line)
    assert quality.enrich(db, event).official_context == line
    prior = event.model_copy(update={"official_context": "Meta Platforms signed."})
    assert quality.enrich(db, prior) == prior


def check(event, part, reply):
    codes = []
    details = []
    result = judge(
        event,
        lookup=lambda **kw: [part],
        generate=lambda _: json.dumps(reply),
        on_hold=codes.append,
        on_rejection=codes.append,
        on_invalid_fields=details.append,
        prompt_version=quality.VERSION,
    )
    return result, codes, details


def test_subsidiary_is_not_issuer():
    event = EVENT.model_copy(update={"ticker": "GOOGL", "official_context": "Google signed a contract."})
    part = replace(CANDIDATE, ticker="GOOGL")
    assert quality.subsidiary_only(event)
    assert check(event, part, dict(REPLY, relation="direct"))[1] == ["subsidiary_only"]
    assert not quality.subsidiary_only(
        event.model_copy(update={"official_context": "Alphabet and Google signed."})
    )


def test_generic_risk_intro_not_an_explanation():
    event = EVENT.model_copy(
        update={"official_context": "NVIDIA will build a cloud infrastructure facility."}
    )
    assert check(
        event,
        replace(CANDIDATE, text="Our commercial agreements may present risks such as:"),
        dict(REPLY, relation="direct"),
    )[1] == ["intro_only"]
    assert check(event, CANDIDATE, dict(REPLY, relation="direct"))[1] == ["missing_cloud_context"]


def test_rerank_keeps_semantic_candidates_and_no_new_vectors():
    ev = EVENT.model_copy(
        update={"official_context": "Amazon Web Services (AWS) expands its cloud infrastructure."}
    )
    dense = [
        replace(CANDIDATE, part_id=f"risk-{i}", text="Our contracts have risks such as:")
        for i in range(5)
    ]
    cloud = replace(CANDIDATE, text="We offer cloud infrastructure through AWS.")
    ranked = quality.rank(ev, dense, dense + [cloud], 5)
    assert ranked[0] == cloud and len(ranked) == len({p.part_id for p in ranked}) == 5
    assert sum(p in dense for p in ranked) >= 2


def test_broad_technology_not_action():
    event = EVENT.model_copy(
        update={"title_ko": "무역 협정 체결", "summary_ko": "초지능 산업 거래 확대"}
    )
    part = replace(CANDIDATE, text="International trade in super intelligence technology.")
    reply = dict(REPLY, link="regulation", news_span="초지능 산업", filing_span="super intelligence")
    assert check(event, part, reply)[1] == ["sector_only"]


def test_indirect_control():
    event = EVENT.model_copy(
        update={"title_ko": "통신사 요금 면제", "summary_ko": "통신사가 GeForce NOW 요금을 면제한다."}
    )
    part = replace(CANDIDATE, text="GeForce NOW streams games.")
    reply = dict(REPLY, link="product", news_span="GeForce NOW", filing_span="GeForce NOW")
    assert check(event, part, reply)[0].relation == "indirect"
    assert check(event, replace(part, published_at="2030-01-01T00:00:00Z"), reply)[1] == [
        "invalid_candidates"
    ]


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("이유/위험", "slash"),
        ("문장 漢", "han_character"),
        ("이유 **비밀**", "markup"),
        ("형식\n오류", "line_break"),
        ("링크 https://example.org", "reference_or_link"),
    ],
)
def test_unsafe_explanation_not_stored(raw, code):
    result, codes, details = check(EVENT, CANDIDATE, dict(REPLY, unknown_ko=raw))
    assert result.state == "failed" and codes == ["invalid_unknown_ko"]
    assert details[0]["unknown_ko"] == code and raw not in str(details)


def test_transport_failure_stops_experiment(monkeypatch):
    def fail(*a, **kw):
        raise RngdError("timeout")

    from app.news_loop import Meter

    monkeypatch.setattr(Meter, "_run", fail)
    with pytest.raises(Problem, match="timeout"):
        TrialMeter._run(object.__new__(TrialMeter))


def test_gpu_campus_needs_hardware():
    event = EVENT.model_copy(
        update={"official_context": "NVIDIA will open a data center using US GPUs."}
    )
    weak = replace(CANDIDATE, text="General trade barriers and tariffs could affect revenue.")
    good = replace(CANDIDATE, text="We supply data center GPUs for industrial computing.")
    assert check(event, weak, dict(REPLY, relation="direct"))[1] == ["missing_hardware_context"]
    assert check(event, good, dict(REPLY, relation="direct"))[0].relation == "direct"


def test_staffing_needs_an_action_and_object():
    assert not quality.staffing(
        "Floods affect research and development systems and personnel. Disruptions affect hiring and profit."
    )
    assert not quality.staffing("Over 80 percent of our workforce is technical.")
    assert quality.staffing(
        "Our AI initiatives require increased investment in infrastructure and headcount."
    )
    assert quality.staffing("We recruit and train skilled workers.")
