"""Offline scorer for the six synthetic cases only. No live service or API key."""

import json
from collections import Counter
from pathlib import Path

REPORT = Path(__file__).with_name("rngd-5.6-pilot.json")
COMPANY = {"P1": "unrelated", "P2": "direct", "P3": "indirect"}
EVENT = {
    "P4": ("후속", ["retail", 1], ["retail", 2], 2),
    "P5": ("신규", None, ["created", 1], 3),
    "P6": ("중복", ["retail", 1], ["retail", 1], 2),
}
METHODS = ("name", "plain", "rag", "sqlite", "vector")


def correct(row):
    method, key = row["method"], row["case"]
    if row.get("error") or row.get("storage_error") or row.get("errors"):
        return False
    if any(call["outcome"] != "ok" for call in row["calls"]):
        return False
    if method == "name":
        return row.get("found") is (COMPANY[key] != "unrelated")
    if method in ("plain", "rag"):
        if row.get("prediction") != COMPANY[key]:
            return False
        if method == "plain":
            return True
        refs = row.get("references", [])
        candidates = row.get("candidates", [])
        return (
            0 < len(candidates) <= 5
            and len(candidates) == len(set(candidates))
            and len(refs) == len(set(refs))
            and set(refs) <= set(candidates)
            and bool(refs) == (COMPANY[key] != "unrelated")
        )
    expected = EVENT[key]
    return (
        (row.get("relation"), row.get("target"), row.get("saved"), row.get("card_count")) == expected
        and (expected[1] is None or expected[1] in row["candidates"])
    )


def evaluate(data):
    if data["mode"] != "synthetic-pilot" or data["finished"] is not True:
        raise ValueError("Expected a completed synthetic pilot")
    rows = data["rows"]
    expected = {(case, method) for method in METHODS for case in (
        COMPANY if method in METHODS[:3] else EVENT
    )}
    if len(rows) != len(expected) or {(r["case"], r["method"]) for r in rows} != expected:
        raise ValueError("Missing or repeated case")
    calls = [c for row in rows for c in row["calls"]]
    if len(calls) > 27 or any(c["task"] not in ("generate", "embed") for c in calls):
        raise ValueError("Unexpected pilot requests")
    for method in METHODS:
        units = [r for r in rows if r["method"] == method]
        counts = Counter(c["task"] for r in units for c in r["calls"])
        misses = [r["case"] for r in units if not correct(r)]
        yield method, len(units) - len(misses), misses, counts, sum(r["wall_ms"] for r in units)


if __name__ == "__main__":
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    print("합성 예비 실험 전용. 기업명은 이진, 나머지는 3분류 또는 사건 처리 결과.")
    for method, total, misses, counts, ms in evaluate(report):
        print(method, f"{total}/3", "불일치", misses, dict(counts), f"{ms}ms")
