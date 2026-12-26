"""Check the two 5.2 allocation tables offline. No database or model required."""

import argparse
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

SHEET = Path(__file__).with_name("평가사례.md")
TYPES = {"C": ("직접", "간접", "무관"), "E": ("신규", "중복", "후속")}
EXCLUDED = (
    "license-notice-20231017",
    "export-rule-20231017",
    "lunch-hours-20231017",
    "2023.10.17-bis-press-release-acs-sme-rules-final-js",
)


def source(value):
    date, url, location = value.split(maxsplit=2)
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not location
        or location == "대기"
    ):
        raise ValueError("근거 URL과 위치 확인")
    return datetime.strptime(date, "%Y-%m-%dT%H:%M:%SZ"), url.split("#")[0]


def validate(text, *, ready=False):
    counts = {key: Counter() for key in TYPES}
    seen, inputs, articles = set(), set(), set()
    approved = Counter()
    measured = Counter()
    section = None
    for line in text.splitlines():
        if line.startswith("## "):
            section = {"## 기업 관련성": "C", "## 사건 구분": "E"}.get(line)
        if not line.startswith("|") or line.startswith(("| ID |", "| --- |")):
            continue
        fields = [field.strip() for field in line.strip("|").split("|")]
        if not section or len(fields) != 11 or not all(fields):
            raise ValueError("표 위치, 열 수, 빈칸 확인")
        key, group, _, item, target, first, other, label, reason, team, status = fields
        if key in seen or not re.fullmatch(section + r"(?:0[1-9]|[12][0-9]|30)", key):
            raise ValueError(f"{key} 중복 또는 잘못된 사례 ID")
        seen.add(key)
        counts[section][group] += 1
        if any(name in unquote(line).casefold() for name in EXCLUDED):
            raise ValueError(f"{key} 시연 사례 제외")
        if status not in ("미측정", "기록완료"):
            raise ValueError(f"{key} 결과 상태 확인")
        if item != "대기":
            identity = (
                section,
                item.casefold(),
                target.upper() if section == "C" else "",
            )
            if identity in inputs:
                raise ValueError(f"{key} 평가 입력 중복")
            inputs.add(identity)
        if label == "미확정":
            if status != "미측정":
                raise ValueError(f"{key} 정답 확정 전 결과 입력")
            continue
        if label != group or "대기" in (item, target, reason, team):
            raise ValueError(f"{key} 정답, 배정 또는 자료 누락 확인")
        people = [p.strip() for p in team.split("/")]
        if (
            len(people) != 2
            or not all(people)
            or people[0] == people[1]
            or "대기" in people
        ):
            raise ValueError(f"{key} 독립 검토자 확인")
        if section == "C":
            if not re.fullmatch(r"[A-Z][A-Z0-9.-]*", target):
                raise ValueError(f"{key} 티커 확인")
        elif not (
            target == "없음"
            if group == "신규"
            else re.fullmatch(r"[^@ ]+@[1-9][0-9]*", target)
        ):
            raise ValueError(f"{key} 기준 사건과 버전 확인")
        try:
            at, url = source(first)
            prior, ref = source(other)
        except ValueError as exc:
            raise ValueError(f"{key} 두 근거의 UTC 시각, URL, 위치 확인") from exc
        if prior > at or url == ref:
            raise ValueError(f"{key} 미래 자료 또는 동일 근거")
        unit = (section, url, target if section == "C" else "")
        if unit in articles:
            raise ValueError(f"{key} 원문 중복")
        articles.add(unit)
        approved[section] += 1
        measured[section] += int(status == "기록완료")

    for section, labels in TYPES.items():
        if counts[section] != Counter(dict.fromkeys(labels, 10)):
            raise ValueError(f"{section} 유형별 10건과 전체 30건 확인")
    if ready and sum(approved.values()) != 60:
        raise ValueError(
            f"정답 확정 {sum(approved.values())}/60. 원문 검토 전 측정 보류"
        )
    return [
        f"{key} 배정 30, 정답 확정 {approved[key]}, 측정 기록 {measured[key]}"
        for key in TYPES
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ready", action="store_true", help="Require 60 reviewed cases"
    )
    args = parser.parse_args()
    try:
        print(*validate(SHEET.read_text(encoding="utf-8"), ready=args.ready), sep="\n")
    except ValueError as error:
        parser.error(str(error))
