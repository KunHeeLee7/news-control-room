"""Offline checks for the 5.6-C.1 source pairs before any answers are assigned."""

import re
from datetime import datetime, timedelta
from pathlib import Path

from check_evaluation import EXCLUDED, SHEET, source, validate

REVIEW = Path(__file__).with_name("원문검토-5.6-C.1.md")
SEC = "https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm"
ALIAS = re.compile(r"엔비디아|엔비디어|앤비디아|nvidia|nvda", re.IGNORECASE)


def paired(value, paragraph):
    when, url = source(value)
    stamp, _, location = value.split(maxsplit=2)
    match = re.search(
        r"\[([^]]+)\]\("
        + re.escape(url)
        + r"\) · "
        + re.escape(stamp + " · " + location)
        + "$",
        paragraph,
        re.MULTILINE,
    )
    if not match:
        raise ValueError("검토표 원문·시각·위치 불일치")
    if url == SEC:
        if match[1] != "SEC 접수" or stamp != "2023-02-24T22:23:43Z":
            raise ValueError("SEC 접수 시각")
        return when, url
    local, zone = match[1].rsplit(" ", 1)
    # All non-SEC sources in this edition show Eastern time, to the minute.
    clock = datetime.strptime(local, "%Y-%m-%d %H:%M")
    offset = {"EST": 5, "EDT": 4}.get(zone)
    if not offset or clock + timedelta(hours=offset) != when:
        raise ValueError("동부 시각과 UTC 불일치")
    return when, url


def check(sheet, review):
    validate(sheet)
    blocks = re.split(r"^### (R\d\d) · ", review, flags=re.MULTILINE)
    cards = dict(zip(blocks[1::2], blocks[2::2], strict=True))
    if len(blocks) != 121 or set(cards) != {f"R{n:02d}" for n in range(1, 61)}:
        raise ValueError("검토 번호 또는 개수")
    urls, titles, dates = set(), set(), []
    for line in sheet.splitlines():
        if not re.match(r"^\| [CE]\d\d \|", line):
            continue
        key, group, title, item, target, first, other, *answers = (
            line.strip("|").strip().split(" | ")
        )
        card = cards.pop(item.removeprefix("input-"), "")
        company = key.startswith("C")
        kind = "기업 · NVDA" if company else "사건"
        if not card.startswith(f"{kind}\n\n**{title}**<br>\n"):
            raise ValueError(f"{key} 검토표 연결")
        summary = card.splitlines()[3].strip()
        if (
            not summary
            or title in titles
            or any(x in card.casefold() for x in EXCLUDED)
        ):
            raise ValueError(f"{key} 제목·요약 또는 제외 사례")
        titles.add(title)
        if answers != ["미확정", "대기", "대기", "미측정"] or target != (
            "NVDA" if company else "대기"
        ):
            raise ValueError(f"{key} C.1 미확정 상태 확인")
        if re.search(
            r"\b[CE]\d\d\b|input-R\d\d|직접|간접|무관|중복|후속|신규 사건", card
        ):
            raise ValueError(f"{key} 배정 노출 확인")
        if not re.search(r"^판정 _+　근거 _+　대상 _+$", card, re.MULTILINE):
            raise ValueError(f"{key} 빈 검토란 확인")
        at, url = paired(first, card)
        prior, ref = paired(other, card)
        if url in urls or url == ref or at <= prior:
            raise ValueError(f"{key} 원문 중복 또는 시간 순서")
        urls.add(url)
        if company:
            if ref != SEC or not re.search(
                r"nvda-fy23 v1 Item 1 business-(0[1-9]|[1-9]\d|10[0-7])$", other
            ):
                raise ValueError(f"{key} 공시 위치")
            if group == "간접" and ALIAS.search(title + summary):
                raise ValueError(f"{key} 기업 이름 노출")
        else:
            if not re.search(
                r"^- 앞선 카드 · .+<br>$", card, re.MULTILINE
            ) or at - prior > timedelta(days=60):
                raise ValueError(f"{key} 앞선 카드 또는 60일 범위")
            dates.append(at - prior)
    if cards or len(urls) != 60 or len(dates) != 30:
        raise ValueError("원문 또는 검토표 누락")
    return f"입력 {len(urls)}건, 근거 120곳, 사건 시간 차 {min(dates)} ~ {max(dates)}"


if __name__ == "__main__":
    print(check(SHEET.read_text(encoding="utf-8"), REVIEW.read_text(encoding="utf-8")))
