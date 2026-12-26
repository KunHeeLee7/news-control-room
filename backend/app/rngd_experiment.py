"""Reproducible FY23 retrieval check. No network unless --run is supplied."""

import argparse
import json
import math
import sqlite3
import sys
import warnings
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from getpass import GetPassWarning, getpass
from time import monotonic

from chromadb.errors import ChromaError

from .company_knowledge import DEMO_PATH, DOC_ID, load_version
from .db import LIVE, Database
from .demo_matches import EVENT
from .filing_index import FilingIndex, _id, _metadata
from .matches import MatchInput, Relation, judge
from .rngd import RngdClient, RngdError, RngdSettings

MODEL = "furiosa-ai/Qwen3-Embedding-8B"
GENERATOR = "furiosa-ai/gemma-4-31B-it-FP8-block"
DIM = 4096
TARGET = "risk-151"
BATCH = 16
PROMPT_VERSION = 5


@dataclass(frozen=True)
class Case:
    event: MatchInput
    expected: Relation
    target: str | None


# Synthetic controls share a timestamp, a company and the exact same model path.
# Only the scorer sees the expected class and the target paragraph.
CASES = (
    Case(
        EVENT.model_copy(
            update={
                "event_id": "license-notice-20231017",
                "article_id": 2,
                "title_ko": "엔비디아, 중국 수출용 A100·H100 허가 절차 안내",
                "summary_ko": "엔비디아가 중국 고객에게 A100과 H100이 들어간 시스템의 수출 허가 절차를 안내했다.",
            }
        ),
        "direct",
        TARGET,
    ),
    Case(EVENT, "indirect", TARGET),
    Case(
        EVENT.model_copy(
            update={
                "event_id": "lunch-hours-20231017",
                "article_id": 3,
                "title_ko": "새봄반도체, 본사 구내식당 점심시간 변경",
                "summary_ko": "새봄반도체가 본사 직원 전용 구내식당의 점심 배식 시간을 30분 연장했다.",
            }
        ),
        "unrelated",
        None,
    ),
)


def inspect_index(index, parts):
    """Only verified paragraphs from this single version belong in the experiment."""
    wanted = {_id(p): p for p in parts}
    rows = index.collection.get(include=["documents", "metadatas", "embeddings"])
    norms = []
    for key, text, meta, vector in zip(
        rows["ids"], rows["documents"], rows["metadatas"], rows["embeddings"], strict=True
    ):
        p = wanted.pop(key, None)
        if p is None or text != p.text or meta != _metadata(p):
            raise ValueError("Unexpected filing row")
        norm = math.hypot(*vector)
        if len(vector) != index.dimension or not math.isclose(norm, 1, abs_tol=1e-5):
            raise ValueError("Invalid stored vector")
        norms.append(norm)
    pending = [part.part_id for part in wanted.values()]
    return {
        "verified": len(norms),
        "remaining": len(pending),
        "next": pending[0] if pending else None,
        "min_norm": min(norms, default=None),
        "max_norm": max(norms, default=None),
    }


def timer(calls):
    def timed(task, invoke, value):
        entry = {"task": task, "inputs": len(value) if isinstance(value, list) else 1}
        calls.append(entry)
        start = monotonic()
        try:
            result = invoke(value)
            entry["status"] = "ok"
            return result
        except RngdError as error:
            entry["status"] = error.code
            entry["http"] = error.status
            raise
        finally:
            entry["ms"] = round((monotonic() - start) * 1000)

    return timed


def experiment(open_index, parts, event, client, report):
    """Keep only timings, IDs and the validated judgment. Never store raw replies."""
    first = parts[0]
    key = (first.company_id, first.document_id, first.document_version)
    calls = report["requests"] = []

    timed = timer(calls)

    def batch(texts):
        return timed("paragraphs", client.embed_batch, texts)

    with closing(open_index()) as index:
        report["before"] = inspect_index(index, parts)
        if client is None:
            return
        report["added"] = index.index_version(
            *key, embed=client.embed, embed_batch=batch, batch_size=BATCH
        )

    def unexpected(_):
        raise RuntimeError("Reopening should not require an embedding")

    with closing(open_index()) as index:
        report["reopened"] = inspect_index(index, parts)
        if report["reopened"]["remaining"] or index.index_version(*key, embed=unexpected):
            raise RuntimeError("Incomplete or non-idempotent index")
        evaluate(index, parts, Case(event, "indirect", TARGET), client, report, timed)


def evaluate(index, parts, case, client, report, timed):
    event = case.event
    report.update(
        event=event.event_id,
        target=case.target,
        prompt_version=PROMPT_VERSION,
        expected_label=case.expected,
        query=f"{event.title_ko} {event.summary_ko}",
    )
    vector = timed("query", client.embed, report["query"])
    start = monotonic()
    hits = index.search(vector, company_id=event.company_id, event_at=event.published_at, limit=5)
    report["search_ms"] = round((monotonic() - start) * 1000, 2)
    report["after_search"] = index.collection.count()
    if len(parts) != report["after_search"] or any(p not in parts for p in hits):
        raise RuntimeError("Evidence changed")
    ids = report["top5"] = [p.part_id for p in hits]
    report["target_rank"] = ids.index(case.target) + 1 if case.target in ids else None

    def record_rejection(code: str) -> None:
        report["rejection_code"] = code

    def record_fence() -> None:
        report["json_fence"] = True

    def record_invalid(info: dict) -> None:
        report["diagnostic"] = info

    result = judge(
        event,
        lookup=lambda **_: hits,
        generate=lambda prompt: timed("generate", client.generate, prompt),
        on_rejection=record_rejection,
        on_json_fence=record_fence,
        on_invalid_fields=record_invalid,
    )
    report["judgment"] = result.model_dump(mode="json")
    report["expected_relation"] = result.state == "done" and result.relation == case.expected
    report["review_required"] = True
    report["target_cited"] = any(ref.part_id == case.target for ref in result.evidence_pairs)
    evidence_ok = (
        report["target_rank"] is not None and report["target_cited"]
        if case.target
        else not result.evidence_pairs
    )
    report["passed"] = report["expected_relation"] and evidence_ok


def suite(open_index, parts, client, report):
    """Reuse a complete index. Stop on transport errors, keep classification misses."""
    rows = report["cases"] = []
    report["prompt_version"] = PROMPT_VERSION
    with closing(open_index()) as index:
        report["before"] = inspect_index(index, parts)
        if report["before"]["remaining"]:
            raise RuntimeError("Complete the filing index before running the suite")
        for case in CASES:
            row = {
                "event": case.event.event_id,
                "query": f"{case.event.title_ko} {case.event.summary_ko}",
                "expected_label": case.expected,
                "target": case.target,
                "requests": [],
            }
            rows.append(row)
            if client is None:
                continue
            evaluate(index, parts, case, client, row, timer(row["requests"]))
            if any(req["status"] != "ok" for req in row["requests"]):
                report["error"] = row["requests"][-1]["status"]
                return
        if client is not None:
            report["passed"] = len(rows) == len(CASES) and all(row["passed"] for row in rows)


def live_client():
    try:
        settings = RngdSettings.load()
    except RngdError as exc:
        if exc.code != "missing_RNGD_API_KEY" or not sys.stdin.isatty():
            raise
        # No key in the command line, env file or permanent environment.
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            settings = RngdSettings.load(api_key=getpass("RNGD project key: "))
    if (settings.base_url, settings.model, settings.embedding_model, settings.dimension) != (
        "https://endpoint.access.furiosa.dev/v1",
        GENERATOR,
        MODEL,
        DIM,
    ):
        raise ValueError("Unexpected endpoint or model configuration")
    return RngdClient(replace(settings, max_retries=0), db=Database(LIVE))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Call RNGD and save a local JSON report")
    parser.add_argument(
        "--suite", action="store_true", help="Check three synthetic cases on a complete index"
    )
    args = parser.parse_args()
    if not DEMO_PATH.is_file():
        parser.error("Prepare the FY23 filing database first")
    source = Database(DEMO_PATH, demo=True)
    parts = load_version(source, 1)
    if len(parts) != 289 or not any(p.document_id == DOC_ID and p.part_id == TARGET for p in parts):
        parser.error("Unexpected corpus")
    folder = DEMO_PATH.parent / "rngd25.chroma"

    def open_index():
        return FilingIndex(source, model=MODEL, dimension=DIM, folder=folder)

    started = datetime.now(UTC)
    report = {
        "utc": started.isoformat(),
        "embedding": MODEL,
        "generation": GENERATOR,
        "dimension": DIM,
        "document": DOC_ID,
        "version": 1,
        "paragraphs": len(parts),
        "mode": "live" if args.run else "offline",
    }
    try:
        client = live_client() if args.run else None
        if args.suite:
            suite(open_index, parts, client, report)
        else:
            report.update(
                target=TARGET, event=EVENT.event_id, query=f"{EVENT.title_ko} {EVENT.summary_ko}"
            )
            experiment(open_index, parts, EVENT, client, report)
    except (
        ValueError,
        RuntimeError,
        RngdError,
        OSError,
        sqlite3.Error,
        ChromaError,
        EOFError,
        GetPassWarning,
    ) as exc:
        # SDK exceptions may contain prompts or authorization headers.
        report["error"] = exc.code if isinstance(exc, RngdError) else type(exc).__name__
    output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.run:
        path = folder.parent / f"experiment-{started:%Y%m%dT%H%M%S%fZ}.json"
        with path.open("x", encoding="utf-8") as stream:
            stream.write(output + "\n")
        print(path)
    print(output)
    if "error" in report:
        return 1
    if args.run and not report["passed"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
