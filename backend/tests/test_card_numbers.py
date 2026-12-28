from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_pipeline import CARD

from app.pipeline import _numbers, draft_card
from app.rngd import RngdError


@pytest.mark.parametrize(
    ("source", "same"),
    [
        ("3,810 billion cubic feet (Bcf)", "3810 Bcf"),
        ("3,810 Bcf", "３８１０Ｂｃｆ"),
        ("3,810", "3810"),
        ("3,810.5", "3810.5"),
        ("+2 percent", "+2퍼센트"),
        ("3.2 percentage points", "3.2%포인트"),
        ("−2 %", "-2%"),
        ("48 states", "48개 주"),
        ("-$3,810", "- $ 3810"),
        ("2 percent", "2%"),
        ("2 percentage points", "2 % p"),
        ("2 percent points", "2퍼센트 포인트"),
        ("2% points", "2%p"),
        ("3,810 billion cubic feet per day", "3810 Bcf/d"),
        ("3,810 Bcf/day", "하루 3810 Bcf"),
        ("3,810 million cubic feet", "3810 MMcf"),
        ("3,810.00 Bcf", "3810 Bcf"),
        (".5%", "0.50%"),
    ],
)
def test_same_quantity(source, same):
    assert _numbers(source) == _numbers(same) and len(_numbers(source)) == 1


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("above the five-year average", "5년 평균을 웃돌았다."),
        ("its three-year average", "지난 3년간의 평균"),
        ("10-year average", "10년간 평균"),
        ("Five-year average", "５년 평균"),
        ("the two-year average", "2년 평균치"),
    ],
)
def test_average_window_is_a_single_claim(source, translation):
    assert _numbers(source) == _numbers(translation) and len(_numbers(source)) == 1


@pytest.mark.parametrize(
    ("source", "wrong"),
    [
        ("the five-year average", "5년 동안 늘었다."),
        ("the five-year average", "5년 전"),
        ("the five-year average", "5년"),
        ("the five-year average", "5배"),
        ("the five-year average", "5개 주"),
        ("the five-year average", "6년 평균"),
        ("the five-year average", "-5년 평균"),
        ("the five-year average", "5년 평균보다 5% 증가"),
        ("the twenty-five-year average", "5년 평균"),
        ("a twenty five-year average", "5년 평균"),
        ("the five-year high", "5년 평균"),
        ("a five-year agreement", "5년 평균"),
        ("5 years of data", "5년 평균"),
        ("the 15-year average", "5년 평균"),
        ("the 5-year average", "5년 만기"),
    ],
)
def test_window_cannot_authorize_other_units_or_durations(source, wrong):
    assert _numbers(wrong) - _numbers(source)


def test_failed_average_repair_preserves_original_source_and_hides_draft():
    job = {"article_id": 77, "title": "Inventory", "body": "Above the five-year average."}
    client = Mock()
    good = CARD | {"summary_ko": "재고가 예년 평균을 웃돌았다."}
    client.generate_json.side_effect = [CARD | {"summary_ko": "미확인수치 964년 평균"}, good]
    assert draft_card(client, job, SimpleNamespace(action="create")) == good
    first, second = client.generate_json.call_args_list
    assert first.args[1] == second.args[1]
    assert "평균" in second.args[0] and "964" not in str(second)
    assert "미확인수치" not in str(second)


@pytest.mark.parametrize(
    "wrong",
    [
        "38,100 Bcf",
        "3,810억",
        "3810",
        "3,810 million cubic feet",
        "3,810달러",
        "3,810 Tcf",
        "3,810 Bcfe",
        "3,810 Bcf/d",
        "3810 Bcf per day",
        "일일 3810 Bcf",
        "3810 Bcf/일",
        "3.81 Tcf",
        "3,810만 달러",
        "2%포인트",
        "2 % p",
        "2% points",
        "2 percent points",
        "2 percentiles",
        "2bp",
        "2배",
        "-2%",
        "20%",
        "2",
        "48명",
        "11월 12일",
    ],
)
def test_wrong_quantity(wrong):
    values = _numbers("48 states and 3,810 billion cubic feet and almost 2% on November 12")
    assert _numbers(wrong) - values


@pytest.mark.parametrize(
    ("source", "wrong"),
    [
        ("3,810 billion cubic feet per day", "3810 Bcf"),
        ("3,810 Bcfe", "3810 Bcf"),
        ("3810 Mcf", "3810 MMcf"),
        ("3,810.05 Bcf", "3810.5 Bcf"),
        ("2% per day", "2%p"),
        ("2% projected", "2%p"),
        ("2%p", "2%"),
        ("2 percentiles", "2%"),
        ("released on November 12", "12"),
        ("April 1–October 31", "31"),
        ("2026-11-18", "-18"),
        ("2026-11-18", "2026-11-19"),
        ("November 12", "October 12"),
    ],
)
def test_distinct_units_and_values(source, wrong):
    assert _numbers(wrong) - _numbers(source)


@pytest.mark.parametrize("field", [key for key in CARD if key != "importance"])
def test_all_text_fields_reject_unsupported_quantity(field):
    job = {"article_id": 77, "title": "Inventory", "body": "Nearly 2%", "diagnostics": []}
    client = Mock()
    client.generate_json.return_value = CARD | {field: "변동 폭 2 % p"}
    with pytest.raises(RngdError, match="invalid_card"):
        draft_card(client, job, SimpleNamespace(action="create"))
    assert client.generate_json.call_count == 2
    error = {"article_id": 77, "stage": "card", "code": "unsupported_number", "field": field}
    assert job["diagnostics"] == [error, error]


def test_only_text_in_generator_window_can_support_numbers():
    job = {
        "article_id": 1,
        "title": "Inventory",
        "body": "a " * 2500 + "3,810 Bcf",
        "diagnostics": [],
    }
    client = Mock()
    good = CARD | {"summary_ko": "재고가 늘었습니다."}
    client.generate_json.side_effect = [CARD | {"summary_ko": "재고는 3810 Bcf입니다."}, good]
    assert draft_card(client, job, SimpleNamespace(action="create")) == good
    assert client.generate_json.call_count == 2
    assert job["diagnostics"][0]["field"] == "summary_ko"


def test_unqualified_count_does_not_license_a_new_counting_unit():
    # A source may count projects while the draft counts the industries they serve.
    job = {
        "article_id": 67,
        "title": "Agency launches 5 new projects",
        "body": "The projects cover several industries.",
        "diagnostics": [],
    }
    client = Mock()
    good = CARD | {"summary_ko": "여러 산업을 지원하는 사업이 시작됐습니다."}
    client.generate_json.side_effect = [CARD | {"summary_ko": "5개 산업을 지원합니다."}, good]
    assert draft_card(client, job, SimpleNamespace(action="create")) == good
    assert client.generate_json.call_count == 2
    assert job["diagnostics"] == [
        {"article_id": 67, "stage": "card", "code": "unsupported_number", "field": "summary_ko"}
    ]
