"""One foreground comparison of the frozen 6.5-A sample. Never run a command queue."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

import httpx

from .annual_setup import DIM, ENDPOINT, GENERATOR, MODEL, live_client
from .budget_trial import AUTO_CAP, experiment, prepare_copy
from .db import LIVE, Database, stamp, time_of
from .match_store import visible_match
from .news_loop import Meter, exclusive
from .quality import VERSION
from .recheck65 import control, decisions
from .repair_trial import require
from .rngd import RngdError, RngdSettings
from .sec_annual import Problem, record


def simulated(request):
    if request.url.path.endswith("/embeddings"):
        return httpx.Response(200, json={"data": [{"embedding": [1.0] + [0.0] * (DIM - 1)}]})
    message = json.loads(request.content)["messages"][-1]["content"]
    if '"facts"' in message and '"question"' in message:
        answer = {
            "answer": "이전 공시에는 인력 확보에 대한 위험이 있습니다."
            if "이 발표에서" in message and "그 공시에는" not in message
            else "공시에서는 이민 정책을 설명했습니다.",
            "citations": [1, 2],
        }
    else:
        obj = json.loads(message.splitlines()[-1])
        direct = obj["ticker"] == "MSFT" and "화이트칼라" in obj["title_ko"]
        positive = "GeForce NOW" in obj["summary_ko"]
        answer = {
            "relation": "indirect" if positive else "direct" if direct else "unrelated",
            "candidate_numbers": [1] if direct or positive else [],
            "link": "product" if positive else "",
            "news_span": "GeForce NOW" if positive else "",
            "filing_span": "GeForce NOW" if positive else "",
            "reason_ko": "인력 확보와 관련된 조치입니다.",
            "unknown_ko": "실제 영향은 확인되지 않았습니다.",
        }
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})


class TrialMeter(Meter):
    """Never continue sending after a transport or quota failure."""

    def _run(self, *args, **kwargs):
        try:
            return super()._run(*args, **kwargs)
        except RngdError as exc:
            raise Problem(exc.code) from None


def verify(db, ledger, report):
    pairs = decisions(db)
    require(pairs == report["pairs"] and len(pairs) == 40)
    candidates = {item["article"]: item["candidates"] for item in report["rounds"]}
    require(len(candidates) == 4 and sum(map(len, candidates.values())) == 35)
    with db.transaction() as c:
        ids = dict(c.execute("select id,event_id from articles where event_id is not null"))
        require(
            not c.execute("pragma foreign_key_check").fetchall()
            and c.execute("pragma integrity_check").fetchone()[0] == "ok"
        )
    for aid, ticker, state, relation, part in pairs:
        if state == "pending":
            require(ticker not in candidates[aid])
        else:
            require(ticker in candidates[aid])
        if relation in ("direct", "indirect"):
            v = visible_match(db, ids[aid], 1, ticker)
            require(
                v
                and v.primary.part_id == part
                and part in candidates[aid][ticker]
                and time_of(v.primary.published_at) <= time_of(v.article.published_at)
            )
    receipts = report["automatic"] + report["questions"] + report["extra"]
    require(len(receipts) == len(set(receipts)) == 42)
    expected = []
    for item in report["rounds"]:
        expected += ["auto:embed"] + ["auto:generate"] * len(item["candidates"])
    expected += ["ask:generate"] * 2 + ["auto:generate"]
    with ledger.transaction() as c:
        calls = [
            c.execute(
                "select task,outcome,elapsed_ms,model from model_calls where request_id=?", (rid,)
            ).fetchone()
            for rid in receipts
        ]
    require(
        all(
            row
            and row[0] == task
            and row[1] == "ok"
            and row[3] == (MODEL if task.endswith("embed") else GENERATOR)
            for row, task in zip(calls, expected, strict=True)
        )
    )
    report["ledger_ms"] = sum(r[2] for r in calls)
    report["counts"] = dict(Counter(r[3] or r[2] for r in pairs))
    report["checked"] = True


def run(folder, live):
    report = {"mode": "live" if live else "offline", "status": "incomplete", "checked": False}
    db = prepare_copy(folder, report)
    path = folder / "report.json"
    if live:
        cfg = live_client().settings
        require(cfg.model == GENERATOR)
        ledger = Database(LIVE)
        transport = None
    else:
        cfg = RngdSettings(
            "https://offline.invalid/v1", "offline-placeholder", GENERATOR, MODEL, DIM, 30, max_retries=0
        )
        ledger = db
        transport = httpx.MockTransport(simulated)
    auto = TrialMeter(cfg, ledger, AUTO_CAP, transport, purpose="auto")
    ask = TrialMeter(cfg, ledger, 2, transport, purpose="ask")
    extra = TrialMeter(cfg, ledger, 1, transport, purpose="auto")
    report["extra"] = extra.ids
    try:
        require(auto.room() == AUTO_CAP and ask.room() == 2)
        # Preserve a failed service result but still collect the independent positive control.
        try:
            experiment(db, auto, ask, report, path, version=VERSION)
        except Problem as exc:
            if str(exc) != "trial_mismatch" or len(auto.ids) != AUTO_CAP:
                raise
            report["main_check"] = "review"
        report["control"] = control(db, extra, version=VERSION)
        verify(db, ledger, report)
        report["status"] = (
            "review"
            if "main_check" in report or report["control"]["relation"] != "indirect"
            else "measured"
        )
    finally:
        report["finished"] = stamp()
        record(path, report)
        print(
            report["mode"],
            report["status"],
            len(auto.ids) + len(ask.ids) + len(extra.ids),
            report.get("counts"),
            flush=True,
        )
    return report


def check_offline():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        report = run(Path(temp) / "simulation", False)
        require(report["status"] == "measured")
        return report["ledger_ms"]


def previous(base):
    """Validate the most recent existing live report. Never import prior scores into this run."""
    for path in sorted(base.glob("*/report.json"), reverse=True):
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("mode") != "live" or saved.get("status") not in ("measured", "review"):
            continue
        trial = path.with_name("trial.sqlite3")
        require(trial.is_file() and LIVE.is_file() and saved["checked"] is True)
        checked = saved.copy()
        verify(Database(trial), Database(LIVE), checked)
        require(checked == saved)
        return {
            "status": "verified",
            "source": path.parent.name,
            "version": saved["version"],
            "ledger_ms": saved["ledger_ms"],
            "counts": saved["counts"],
        }
    return {"status": "absent"}


def connectivity():
    """Probe the fixed host without a credential, a redirect, or a retry."""
    try:
        response = httpx.get(ENDPOINT + "/models", timeout=5, follow_redirects=False, trust_env=False)
    except httpx.HTTPError:
        return "unreachable"
    # Unauthorized is an expected response for a probe without a key.
    if response.status_code not in (200, 401):
        return f"probe_http_{response.status_code}"
    return "reachable"


def automate(base):
    summary = {"version": VERSION, "start": stamp(), "live": "not_run", "offline": "not_run"}
    try:
        summary["offline"] = "failed"
        check_offline()
        summary["offline"] = "passed"
        summary["previous"] = previous(base)
        summary["preflight"] = "invalid_settings"
        try:
            cfg = RngdSettings.load()
        except RngdError as exc:
            if exc.code == "missing_RNGD_API_KEY":
                summary["preflight"] = "missing_key"
            return 3
        if (cfg.base_url, cfg.model, cfg.embedding_model, cfg.dimension) != (
            ENDPOINT,
            GENERATOR,
            MODEL,
            DIM,
        ):
            return 3
        summary["preflight"] = connectivity()
        if summary["preflight"] != "reachable":
            return 3
        folder = base / time_of().strftime("%Y%m%dT%H%M%S%fZ")
        summary.update(live="incomplete", folder=folder.name)
        result = run(folder, True)
        summary["live"] = result["status"]
        return 0 if result["status"] == "measured" else 2
    finally:
        summary["end"] = stamp()
        record(base / "automation.json", summary)
        print(json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--auto", action="store_true")
    args = parser.parse_args()
    if args.check:
        check_offline()
        return
    base = LIVE.parent / "check65a1"
    with exclusive(base / "trial"):
        if args.auto:
            raise SystemExit(automate(base))
        folder = base / time_of().strftime("%Y%m%dT%H%M%S%fZ")
        print("Checking local filings.", folder, flush=True)
        run(folder, True)


if __name__ == "__main__":
    try:
        main()
    except (Problem, RngdError, OSError, EOFError, KeyboardInterrupt, ValueError) as exc:
        print(
            "Trial stopped.", type(exc).__name__, "Check the local report. Do not retry automatically."
        )
        raise SystemExit(2) from None
