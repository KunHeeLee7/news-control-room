"""Offline check of the shared 5.6-B.1 evidence. Do not read the independent exam."""

import json
import re
from pathlib import Path

REPORT = Path(__file__).with_name("rngd-5.6-B.1.json")
EXPECTED = {
    "P1": "unrelated",
    "P2": "direct",
    "P3": "indirect",
    "R1": "direct",
    "R2": "indirect",
    "R3": "unrelated",
    "N1": "held",
}


def require(value, name):
    if not value:
        raise ValueError(name)


def evaluate(data):
    require(data["mode"] == "paired-prompts" and data["finished"] is True, "incomplete")
    require(data["versions"] == [6, 7] and data["verified_paragraphs"] == 289, "settings")
    require([r["case"] for r in data["rows"]] == list(EXPECTED), "cases")
    scores = {6: {}, 7: {}}
    for i, row in enumerate(data["rows"]):
        name = row["case"]
        ids, calls = row["candidates"], row["calls"]
        if name == "N1":
            require(ids == ["business-78"], "negative control")
        else:
            require(len(ids) == len(set(ids)) == 5, "candidate count")
        tasks = ([] if name == "N1" else ["embed"]) + ["generate"] * 2
        require([x["task"] for x in calls] == tasks, "call order")
        require(
            all(
                x["outcome"] == "ok" and type(x["elapsed_ms"]) is int and x["elapsed_ms"] >= 0
                for x in calls
            ),
            "receipt",
        )
        versions = [7, 6] if i % 2 else [6, 7]
        require([t["version"] for t in row["trials"]] == versions, "trial order")
        a, b = row["trials"]
        require(a["payload_sha256"] == b["payload_sha256"], "unpaired")
        require(a["prompt_sha256"] != b["prompt_sha256"], "same prompt")
        for t in row["trials"]:
            for field in ("prompt_sha256", "payload_sha256"):
                require(re.fullmatch("[a-f0-9]{64}", t[field]), field)
            refs = t["references"]
            require(len(refs) == len(set(refs)) and set(refs) <= set(ids), "citation")
            expected = EXPECTED[name]
            if name == "N1":
                valid = (
                    t["state"] == "held"
                    and t["hold"] == "model_abstained"
                    and not refs
                    and t["reason"] is None
                    and t["unknown"] is None
                )
            else:
                valid = (
                    t["state"] == "done"
                    and not t["hold"]
                    and t["reason"]
                    and t["unknown"]
                    and bool(refs) == (expected != "unrelated")
                )
                if name in ("R1", "R2"):
                    valid = valid and refs[0] == "risk-151"
            scores[t["version"]][name] = bool(
                valid and t["prediction"] == expected and t["failure"] is None
            )
    return scores


if __name__ == "__main__":
    if not REPORT.is_file():
        raise SystemExit("5.6-B.1 실측 공유본이 아직 없습니다. 이전 예비 결과는 사용하지 않습니다.")
    result = evaluate(json.loads(REPORT.read_text(encoding="utf-8")))
    print("개발용 판정과 인용 형식 검사. 대표 문단의 내용과 설명은 별도 검토.")
    for version, rows in result.items():
        print(
            version,
            sum(rows[k] for k in rows if k != "N1"),
            "/ 6",
            "대조",
            rows["N1"],
            "불일치",
            [k for k, passed in rows.items() if not passed],
        )
