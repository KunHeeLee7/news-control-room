"""Offline fixture only. No model, external requests or database writes."""

import json

from .company_knowledge import ACCEPTED, COMPANY, DOC_ID, TICKER, URL, Paragraph
from .matches import MatchInput, MatchResult, judge

EVENT = MatchInput(
    event_id="export-rule-20231017",
    revision=1,
    company_id=COMPANY,
    ticker=TICKER,
    article_id=1,
    published_at="2023-10-17T14:00:00Z",
    title_ko="미국, 첨단 반도체 수출 통제 기준 변경",
    summary_ko="미국이 중국 등으로 수출하는 첨단 반도체의 통제 기준을 변경한다고 발표했다.",
)
# A short summary for the fixture, not a quotation from a filing.
CANDIDATE = Paragraph(
    COMPANY,
    TICKER,
    DOC_ID,
    1,
    "risk-151",
    ACCEPTED,
    "Item 1A",
    "엔비디아는 A100과 H100의 중국 수출에 적용되는 기존 허가 요건을 설명했다.",
    URL,
)
REPLY = {
    "relation": "indirect",
    "reason_ko": "미국 발표와 엔비디아 공시는 모두 첨단 반도체의 중국 수출 허가 요건과 관련된다.",
    "unknown_ko": "새 기준이 개별 제품에 적용되는지와 매출 영향은 추가 확인이 필요하다.",
    "candidate_numbers": [1],
}


def fixed_reply(prompt: str) -> str:
    return json.dumps(REPLY, ensure_ascii=False)


def demo() -> MatchResult:
    return judge(EVENT, lookup=lambda **_: [CANDIDATE], generate=fixed_reply)


if __name__ == "__main__":
    print("고정 응답 시연 · 실제 AI 판정과 DB 저장 없음")
    print(demo().model_dump_json(indent=2))
