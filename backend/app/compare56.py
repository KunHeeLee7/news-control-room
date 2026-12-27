"""Paired match prompts on shared synthetic controls. No new persistent index."""

import hashlib
import json
from pathlib import Path

from . import live55, matches
from .live55 import require
from .rngd_experiment import CASES

VERSIONS = (6, 7)


class ComparisonClient(live55.MeasuredClient):
    limit = 20


def controls(pilot):
    return [
        *((f"P{i}", event) for i, event in enumerate(pilot, 1)),
        *((f"R{i}", case.event) for i, case in enumerate(CASES, 1)),
        ("N1", pilot[1]),
    ]


def negative(parts):
    hits = tuple(p for p in parts if p.part_id == "business-78")
    require(len(hits) == 1 and "employee development" in hits[0].text, "control_missing")
    return hits


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def manifest(pilot):
    return {
        "versions": VERSIONS,
        "inputs_sha256": digest([(k, e.model_dump()) for k, e in controls(pilot)]),
        "comparison_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def trial(client, event, hits, version):
    holds, errors = [], []
    row = {"version": version}

    def generate(prompt):
        row["prompt_sha256"] = digest(prompt)
        row["payload_sha256"] = digest(json.loads(prompt.split("\n", 1)[1]))
        return client.generate(prompt)

    result = matches.judge(
        event,
        lookup=lambda **_: hits,
        generate=generate,
        prompt_version=version,
        on_hold=holds.append,
        on_rejection=errors.append,
    )
    return row | {
        "state": result.state,
        "prediction": result.relation or result.state,
        "hold": holds[0] if holds else None,
        "failure": errors[0] if errors else None,
        "references": [p.part_id for p in result.evidence_pairs],
        "reason": result.reason_ko,
        "unknown": result.unknown_ko,
    }


def exercise(index, client, parts, pilot, report, checkpoint):
    control = negative(parts)
    rows = report["rows"] = []
    for i, (name, event) in enumerate(controls(pilot)):
        row = {"case": name, "trials": []}
        rows.append(row)
        start = len(client.ids)
        try:
            if name == "N1":
                hits = control
            else:
                vector = client.embed(event.title_ko + " " + event.summary_ko)
                hits = tuple(
                    index.search(
                        vector, company_id=event.company_id, event_at=event.published_at, limit=5
                    )
                )
                require(len(hits) == 5 and all(p in parts for p in hits), "retrieval")
            row["candidates"] = [p.part_id for p in hits]
            for version in VERSIONS if i % 2 == 0 else reversed(VERSIONS):
                result = trial(client, event, hits, version)
                row["trials"].append(result)
                require(result["failure"] != "generation_error", "generation_error")
                require("payload_sha256" in result, "no_generation")
            a, b = row["trials"]
            require(a["payload_sha256"] == b["payload_sha256"], "input_changed")
            require(a["prompt_sha256"] != b["prompt_sha256"], "identical_prompt")
        finally:
            row["requests"] = client.ids[start:]
            report["calls"] = client.receipts()
            checkpoint()
        calls = report["calls"][start:]
        tasks = ([] if name == "N1" else ["embed"]) + ["generate"] * 2
        require(
            [c["task"] for c in calls] == tasks and all(c["outcome"] == "ok" for c in calls), "calls"
        )
        print(name, len(client.ids), flush=True)
    require(len(client.ids) == len(set(client.ids)) == ComparisonClient.limit, "trace")
    require([c["request_id"] for c in report["calls"]] == client.ids, "receipts")
    report["finished"] = True
