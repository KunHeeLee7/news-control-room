"""Scheduled judgments with fixed, locally validated outputs. No provider access."""

import json

import pytest

from app.demo_matches import CANDIDATE, EVENT, REPLY
from app.grounding import VERSION
from app.matches import judge

GOOD = dict(REPLY, link="regulation", news_span="첨단 반도체", filing_span="A100과 H100")


def run(reply, *, event=EVENT, parts=(CANDIDATE,)):
    codes = []
    details = []
    result = judge(
        event,
        lookup=lambda **_: parts,
        generate=lambda _: json.dumps(reply),
        prompt_version=VERSION,
        on_rejection=codes.append,
        on_hold=codes.append,
        on_invalid_fields=details.append,
    )
    return result, codes, details


def test_valid_exposure_can_survive_strict_filter():
    r, codes, _ = run(GOOD)
    assert (r.state, r.relation, codes) == ("done", "indirect", [])
    assert r.evidence_pairs[0].part_id == CANDIDATE.part_id
    assert "filing_span" not in r.model_dump()


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"link": "industry"}, "missing_mechanism"),
        ({"link": None}, "missing_mechanism"),
        ({"news_span": ""}, "missing_span"),
        ({"news_span": "중국 수출에 적용되는"}, "unverified_news_span"),
        ({"filing_span": "첨단 반도체"}, "unverified_filing_span"),
        ({"filing_span": "A10"}, "unverified_filing_span"),
        ({"news_span": "수출"}, "topic_only"),
        ({"candidate_numbers": []}, "missing_citation"),
    ],
)
def test_indirect_requires_verifiable_reference(change, code):
    r, codes, _ = run(GOOD | change)
    assert r.state == "held" and r.relation is None and codes == [code] and not r.evidence_pairs


def test_wrong_lead_and_wrong_date_are_not_usable():
    from dataclasses import replace

    other = replace(CANDIDATE, part_id="business-10", text="기타 위험")
    assert run(GOOD | {"candidate_numbers": [1, 2]}, parts=(other, CANDIDATE))[1] == [
        "unverified_filing_span"
    ]
    assert run(GOOD, parts=(replace(CANDIDATE, published_at="2030-01-01T00:00:00Z"),))[1] == [
        "invalid_candidates"
    ]


@pytest.mark.parametrize(
    ("prose", "code"),
    [
        (None, "null"),
        ("  ", "empty"),
        (["형식"], "wrong_type"),
        ("영업" * 300, "too_long"),
        ("PRIVATE", "missing_korean"),
        ("한국어\n문장", "line_break"),
        ("근거 risk-151", "reference_or_link"),
        ("링크 https://example.org", "reference_or_link"),
        ("이유 **강조**", "invalid_prose"),
    ],
)
def test_malformed_reason_is_not_a_negative_or_a_log(prose, code):
    r, codes, details = run(GOOD | {"reason_ko": prose})
    assert r.state == "failed" and not r.relation and codes == ["invalid_reason_ko"]
    assert details[0]["reason_ko"] == code and "PRIVATE" not in str(details)


def test_link_to_secondary_paragraph_cannot_rescue_invalid_match():
    r, codes, _ = run(GOOD | {"candidate_numbers": [8]})
    assert r.state == "failed" and codes == ["duplicate_or_unknown_candidate"]


def test_weak_topic_is_not_enough():
    ev = EVENT.model_copy(update={"title_ko": "산업과 무역 협정"})
    assert run(GOOD | {"news_span": "무역 협정"}, event=ev)[1] == ["topic_only"]


def test_direct_and_unrelated_have_no_indirect_span_requirement():
    assert run(dict(REPLY, relation="direct"))[1] == ["unnamed_party"]
    event = EVENT.model_copy(update={"official_context": "NVIDIA announced a product launch."})
    assert run(dict(REPLY, relation="direct"), event=event)[0].relation == "direct"
    assert run(dict(REPLY, relation="unrelated", candidate_numbers=[]))[0].relation == "unrelated"
    assert run(dict(REPLY, relation=None, candidate_numbers=[]))[1] == ["model_abstained"]


def test_model_controlled_extra_fields_are_rejected_without_echo():
    r, codes, details = run(GOOD | {"private_field": True})
    assert r.state == "failed" and codes == ["invalid_schema"]
    assert "private_field" not in str(details)
