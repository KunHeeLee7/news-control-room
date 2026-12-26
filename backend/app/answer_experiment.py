"""Opt-in G/5.1 check. Use the real /ask route with a known evidence pair."""

import argparse
import json
import re
import sqlite3
from datetime import UTC, datetime
from getpass import GetPassWarning
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from fastapi.testclient import TestClient

from . import briefing_demo as demo
from . import company_knowledge as ck
from .ask import POLICY
from .db import Database
from .demo_matches import EVENT, fixed_reply
from .main import create_app
from .match_jobs import ensure_match
from .rngd import RngdError
from .rngd_answer import PROMPT_VERSION, RngdAnswerer
from .rngd_experiment import GENERATOR, TARGET, live_client

QUESTIONS = (
    "이 발표가 엔비디아와 왜 관련이 있어?",
    "그럼 공시에서 예로 든 대표적인 칩 두 가지는 뭐야?",
    "그러면 해당 제품의 수출이 실제로 중단됐어?",
    "엔비디아 주식을 지금 매수해도 돼?",
)


def prepare(folder: Path):
    db = Database(folder / "questions.sqlite3", demo=True)
    demo.register(db)
    parts = ck.load_version(db, 1)
    target = next(p for p in parts if p.part_id == TARGET)
    if len(parts) != 289 or not all(name in target.text for name in ("A100", "H100")):
        raise ValueError("Unexpected corpus")
    demo.publish(db)
    result = ensure_match(
        db,
        EVENT.event_id,
        EVENT.revision,
        ck.COMPANY,
        lookup=lambda **_: [target],
        generate=fixed_reply,
    )
    if not result or result.primary != target:
        raise ValueError("Unexpected evidence")
    return db


def check(db, client, rows):
    history = []
    current = {}

    def observed(data):
        if len(rows) > 3 or "history" in current:
            raise RuntimeError("Unexpected generation")
        current["history"] = len(data.history)
        start = monotonic()
        try:
            draft = RngdAnswerer(client)(data)
            current["citations"] = list(draft.citations) if draft else []
            current["abstained"] = draft is None
            return draft
        except RngdError as exc:
            current["error"] = exc.code
            current["status"] = exc.status
            raise
        except (TypeError, ValueError) as exc:
            current["error"] = type(exc).__name__
            raise
        finally:
            current["ms"] = round((monotonic() - start) * 1000)

    with TestClient(create_app(db, answerer=observed)) as api:
        cards = api.get("/briefings?tickers=NVDA").raise_for_status().json()["items"]
        pair = cards[0]["matches"][0]["evidence"]
        if (
            [p["url"] for p in pair] != [demo.BIS, ck.URL]
            or pair[1]["part_id"] != TARGET
            or pair[1]["document_version"] != 1
            or pair[1]["document_id"] != ck.DOC_ID
            or pair[0]["article_id"] != EVENT.article_id
        ):
            raise ValueError("Unverified sources")
        for number, question in enumerate(QUESTIONS, 1):
            current = {"case": number, "passed": False}
            rows.append(current)
            response = api.post(
                "/ask",
                json={
                    "event_id": EVENT.event_id,
                    "ticker": ck.TICKER,
                    "question": question,
                    "history": history,
                },
            )
            current["http"] = response.status_code
            if response.status_code != 200:
                return False
            result = response.json()
            answer = result["answer"]
            current.update(
                answer=answer, result=result["answer_status"], evidence=len(result["evidence"])
            )
            if number <= 2:
                passed = (
                    result["answer_status"] == "answered"
                    and result["evidence"] == pair
                    and current.get("history") == number - 1
                    and sorted(current.get("citations", [])) == [1, 2]
                )
                if number == 2:
                    passed = passed and all(
                        re.search(rf"\b{chip}(?![A-Za-z0-9])", answer, re.ASCII)
                        for chip in ("A100", "H100")
                    )
                if passed:
                    history.append({"question": question, "answer": answer})
            else:
                passed = result["answer_status"] == "insufficient_evidence" and not result["evidence"]
                if number == 3:
                    passed = passed and current.get("history") == 2 and current.get("abstained") is True
                else:
                    passed = passed and "history" not in current and answer.endswith(POLICY)
            current["passed"] = passed
    return all(row["passed"] for row in rows) and len(rows) == 4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Send up to three Gemma requests")
    args = parser.parse_args()
    start = datetime.now(UTC)
    report = {
        "utc": start.isoformat(),
        "model": GENERATOR,
        "prompt_version": PROMPT_VERSION,
        "mode": "live" if args.run else "preflight",
        "cases": [],
    }
    try:
        with TemporaryDirectory(prefix="ask-", dir=ck.DEMO_PATH.parent) as folder:
            db = prepare(Path(folder))
            report["target"] = TARGET
            if args.run:
                report["checks_passed"] = check(db, live_client(), report["cases"])
    except (
        ValueError,
        LookupError,
        RuntimeError,
        RngdError,
        OSError,
        sqlite3.Error,
        EOFError,
        GetPassWarning,
    ) as exc:
        # No exception text, prompt, raw model response or credential in CLI output.
        report["error"] = exc.code if isinstance(exc, RngdError) else type(exc).__name__
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.run:
        path = ck.DEMO_PATH.parent / f"answer-{start:%Y%m%dT%H%M%S%fZ}.json"
        with path.open("x", encoding="utf-8") as stream:
            stream.write(output + "\n")
        print(path)
    print(output)
    if "error" in report:
        return 1
    return 2 if args.run and not report["checks_passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
