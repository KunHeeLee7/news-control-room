"""Independent review should not leak proposed labels or authors."""

import runpy
from pathlib import Path

import pytest

CHECK = runpy.run_path(str(Path(__file__).resolve().parents[2] / "docs/check_evaluation.py"))
FIRST = "2025-05-12T10:00:00Z https://a.test/news section1"
OTHER = "2025-01-10T10:00:00Z https://b.test/filing section2"


def sheet():
    lines = []
    for group, types in CHECK["TYPES"].items():
        lines.append("## 기업 관련성" if group == "C" else "## 사건 구분")
        for n in range(1, 31):
            key = f"{group}{n:02d}"
            label = types[(n - 1) % 3]
            target = "NVDA" if group == "C" else ("없음" if label == "신규" else "hidden@1")
            lines.append(
                f"| {key} | {label} | hint | item{n} | {target} | {FIRST.replace('news', 'news' + str(n))} | {OTHER} | {label} | secret | Kim / Park | 미측정 |"
            )
    return "\n".join(lines)


def test_blind(tmp_path):
    text = sheet()
    assert len(CHECK["validate"](text, ready=True)) == 2
    folder = tmp_path / "new"
    assert CHECK["blind_review"](text, folder) == 60
    content = (folder / "review.md").read_text(encoding="utf8")
    assert "기업 NVDA" in content and "R60" in content
    assert all(
        s not in content for s in ("Kim", "Park", "secret", "C01", "hidden", "hint", "item1", "E30")
    )
    mapping = (folder / "private-map.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(set(mapping)) == 61
    with pytest.raises(FileExistsError):
        CHECK["blind_review"](text, folder)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Kim / Park", "Kim / k i m"),
        ("news1 ", "2023%2D23055.htm "),
        ("news1 ", "license-notice-20231017 "),
        ("a.test/news1 ", "example.org/pilot56 "),
        ("2025-01", "2026-01"),
        ("https://a.test", "http://a.test"),
    ],
)
def test_refuse(old, new):
    with pytest.raises(ValueError):
        CHECK["validate"](sheet().replace(old, new, 1), ready=True)


def test_unreviewed(tmp_path):
    text = sheet().replace("직접 | secret | Kim / Park", "미확정 | 대기 | 대기", 1)
    with pytest.raises(ValueError, match="59/60"):
        CHECK["validate"](text, ready=True)
