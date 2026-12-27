"""Check the two 5.2 allocation tables offline. No database or model required."""

import argparse
import re
import secrets
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

SHEET = Path(__file__).with_name("평가사례.md")
TYPES = {"C": ("직접", "간접", "무관"), "E": ("신규", "중복", "후속")}
EXCLUDED = (
    "2023-23055",
    "example.org/pilot56",
    "게임 대회 운영사, 사내 휴가일 조정",
    "엔비디아, 게임용 드라이버 배포",
    "통신사, 클라우드 게임 요금 면제 확대",
    "march 2024 retail sales growth revised from 0.4% to 0.2%",
    "april 2024 retail sales rise 0.4%",
    "retail sales up 0.4% in march 2024",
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
        or parsed.username is not None
        or parsed.hostname in ("example.org", "example.com", "example.net")
        or not location
        or location == "대기"
    ):
        raise ValueError("근거 URL과 위치 확인")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", date):
        raise ValueError("UTC 시각 확인")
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
        people = ["".join(unicodedata.normalize("NFKC", p).casefold().split()) for p in team.split("/")]
        if (
            len(people) != 2
            or not all(people)
            or people[0] == people[1]
            or any(p in {"대기", "미정", "미확정"} for p in people)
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


def blind_review(text, folder):
    """Generate only reviewable rows. Do not reveal allocations, answer IDs or decisions."""
    validate(text)
    rows = []
    for line in text.splitlines():
        if not re.match(r"^\| [CE]\d{2} \|", line):
            continue
        key, _, _, _, ticker, first, other, *_ = [v.strip() for v in line.strip("|").split("|")]
        if first == other == "대기":
            continue
        at, url = source(first)
        prior, ref = source(other)
        if prior > at or ref == url:
            raise ValueError(f"{key} 비교 근거 확인")
        if key.startswith("C") and not re.fullmatch(r"[A-Z][A-Z0-9.-]*", ticker):
            raise ValueError(f"{key} 티커 확인")
        kind = "기업 " + ticker if key.startswith("C") else "사건"
        rows.append((key, kind, first, other))
    if not rows:
        raise ValueError("두 근거가 있는 사례가 없습니다")
    secrets.SystemRandom().shuffle(rows)
    sheet = [
        "# 독립 검토용 자료", "",
        "기업은 직접·간접·무관, 사건은 신규·중복·후속 중 골라 근거를 적는다. 확신이 없으면 보류한다.",
        "사건의 중복·후속은 대상 카드도 적는다. 검토자 이름과 검토일을 남긴다.", "",
        "| 번호 | 유형 | 새 자료 | 비교 자료 | 판정 | 근거 | 대상 |",
        "|---|---|---|---|---|---|---|",
    ]
    mapping = ["번호,사례"]
    for n, (key, kind, first, other) in enumerate(rows, 1):
        sheet.append(f"| R{n:02d} | {kind} | {first} | {other} | | | |")
        mapping.append(f"R{n:02d},{key}")
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "review.md").write_text("\n".join(sheet)+"\n", encoding="utf-8")
    (folder / "private-map.csv").write_text("\n".join(mapping)+"\n", encoding="utf-8-sig")
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ready", action="store_true", help="Require 60 reviewed cases"
    )
    parser.add_argument("--blind", type=Path, help="New local directory for independent review")
    args = parser.parse_args()
    try:
        text = SHEET.read_text(encoding="utf-8")
        print(*validate(text, ready=args.ready), sep="\n")
        if args.blind:
            print("검토용 파일 생성", blind_review(text, args.blind), "건. review.md만 전달하세요.")
    except (ValueError, FileExistsError) as error:
        parser.error(str(error))
