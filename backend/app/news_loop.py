"""Headless news scheduler. Explicit --service for live storage or --live for a bounded copy."""

import argparse
import json
import math
import os
import re
import time
from collections import Counter
from concurrent.futures import wait
from contextlib import closing, contextmanager, suppress
from datetime import timedelta
from functools import partial
from pathlib import Path

import httpx
from chromadb.errors import ChromaError

from . import company_filings, storage_policy
from .annual_setup import DIM, MODEL, anchors, live_client, prepare, recover_catalog
from .annual_sync import apply_scan
from .budgets import allowances, remaining
from .db import LIVE, Database, stamp, time_of
from .fed_feed import FEED
from .filing_index import FilingIndex, IndexUnavailable
from .index_repair import repair
from .match_recovery import failed_targets, retry_failed
from .pipeline import NewsWorker, SourceScope
from .quality import VERSION as SERVICE_VERSION
from .rngd import RngdClient, RngdError
from .sec_annual import (
    COMPANIES,
    EMAIL,
    Problem,
    annual_client,
    record,
    saved_contact,
    secret,
    source_issues,
)
from .sec_watch import UNREACHED, scan
from .us_feeds import FEEDS, Collectors

TRIAL = ("msft", "nvda", "amzn")
CHECK_EVERY = timedelta(hours=6)
INSTITUTIONS = {
    FEED: "FED",
    **{v.url: ("WH" if k in ("wh", "facts") else k.upper()) for k, v in FEEDS.items()},
}


@contextmanager
def exclusive(db_path):
    """A process crash releases the OS lock. Never unlink a possibly locked file."""
    path = Path(str(Path(db_path).resolve()) + ".worker.lock")
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("a+b") as f:
        if not f.tell():
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("worker_locked") from None
        yield


class Meter(RngdClient):
    """Single-threaded model caller. Limit actual HTTP attempts, including format corrections.

    Without a cap the process keeps running, and only the shared daily allowance stops it.
    """

    def __init__(self, settings, ledger, cap, transport=None, *, purpose=None):
        if settings.max_retries or (cap is not None and not 1 <= cap <= 5000):
            raise ValueError("Expected a bounded run without transport retries")
        super().__init__(settings, db=ledger, transport=transport, purpose=purpose)
        self.cap = cap
        self.ids = []
        self.trouble = self.answered = self.lost = None

    def _request(self, path, payload=None):
        try:
            result = super()._request(path, payload)
        except RngdError as exc:
            code = exc.code if exc.status is None else f"http_{exc.status}"
            self.trouble, self.lost = (code, path) if exc.away else (None, None)
            raise
        self.trouble, self.answered = None, stamp()
        return result

    def reachable(self):
        """After an outage, ask for the free model list before claiming more work.

        The list can answer while a model still does not. Then one word is asked first, so that
        no article spends its three tries on a server that is only half back.
        """
        if self.trouble:
            lost = self.lost
            with suppress(RngdError):
                self.check_models()
                if lost == "embeddings":
                    self.embed("1")
                else:
                    self._run(
                        "generate", self.settings.model, "1", partial(self._generate_once, max_tokens=1)
                    )
        return self.trouble is None

    def left(self):
        return math.inf if self.cap is None else self.cap - len(self.ids)

    def _reserve(self, task, model, attempt):
        if self.left() <= 0:
            raise RngdError("run_budget")
        rid = super()._reserve(task, model, attempt)
        self.ids.append(rid)
        return rid

    def room(self):
        cfg = self.settings
        start, end = cfg.window(time_of())
        with self._db.transaction() as c:
            left = remaining(c, cfg.quota_scope, stamp(start), stamp(end), cfg.daily_limit, self.purpose)
        return min(self.left(), left)

    def snapshot(self):
        cfg = self.settings
        start, end = cfg.window(time_of())
        with self._db.transaction() as c:
            return {
                "reset": stamp(end),
                "daily": allowances(cfg.daily_limit),
                "remaining": {
                    key: remaining(c, cfg.quota_scope, stamp(start), stamp(end), cfg.daily_limit, key)
                    for key in ("setup", "auto", "ask")
                },
                "run_remaining": None if self.cap is None else self.left(),
            }

    @contextmanager
    def maintenance(self):
        original = self.purpose
        try:
            if original is not None:
                self.purpose = "setup"
            yield
        finally:
            self.purpose = original


def status(db):
    with db.transaction() as c:
        return {
            "articles": dict(c.execute("SELECT state,count(*) FROM articles GROUP BY state")),
            "events": c.execute("SELECT count(*) FROM events").fetchone()[0],
            "matches": dict(
                c.execute("""SELECT coalesce(m.relation,m.state),count(*) FROM event_companies m
                JOIN events e ON e.id=m.event_id AND e.revision=m.revision GROUP BY 1""")
            ),
        }


def cycle(db, feeds, meter, index, companies, *, jobs, offset=0, now=None, feed_timeout=None):
    if not 1 <= jobs <= 50 or not companies:
        raise ValueError("Expected 1..50 jobs and selected companies")
    started = stamp()
    start = len(meter.ids)
    futures = feeds.submit(now=now) if feeds is not None else {}
    # In service mode one slow origin cannot hold the other queues between rounds.
    # The collector retains each busy future and persists its own completion/cooldown.
    wait(futures.values(), timeout=feed_timeout)
    results = {
        key: future.result() if future.done() else {"status": "collecting"}
        for key, future in futures.items()
    }
    with db.transaction() as c:
        scopes = {
            sid: SourceScope("US", INSTITUTIONS[url])
            for sid, url in c.execute("SELECT id,feed_url FROM sources WHERE kind='official'")
            if url in INSTITUTIONS
        }
        issuers = {
            url: sid for sid, url in c.execute("SELECT id,feed_url FROM sources WHERE kind='official'")
        }
    scopes.update(
        (issuers[url], SourceScope("US", company_id=row["company_id"]))
        for url, row in company_filings.sources(db, companies).items()
        if url in issuers
    )
    worker = NewsWorker(
        db,
        meter.settings,
        company_ids=companies,
        index=index,
        sources=scopes,
        match_version=SERVICE_VERSION,
    )
    worker.client = meter
    # Recovery gets a slot even when the article queue never empties.
    decision_calls = 1 + len(worker.companies)
    with db.transaction() as c:
        press = c.execute("SELECT 1 FROM sources WHERE kind='news' LIMIT 1").fetchone()
    # A press headline may need one embedding before its first label.
    article_calls = 10 + bool(press and worker.headline_filter())
    online = meter.reachable()
    resumed = worker.resume_one() if online and meter.room() >= decision_calls else None
    processed = []
    stop = "batch"
    for i in range(jobs):
        # Every further article would only burn a try and a call. Collection goes on.
        if meter.trouble:
            break
        # Label twice at most, then two candidate/card attempts per optimistic comparison.
        if meter.room() < article_calls + decision_calls:
            stop = "budget"
            break
        priority = (offset + i) % 4 != 3
        result = worker.run_once(now=now, prioritize=priority, resume_idle=False)
        if not result:
            stop = "idle"
            break
        processed.append(
            {
                k: v
                for k, v in result.items()
                if k
                in (
                    "article_id",
                    "state",
                    "action",
                    "event_id",
                    "revision",
                    "companies",
                    "reason",
                    "prefilter",
                )
            }
        )
        if result.get("reason") in ("quota_exhausted", "run_budget", "reservation_failed"):
            stop = "budget"
            break
    if meter.trouble:
        stop = "offline"
    return dict(
        start=started,
        end=stamp(),
        sources=results,
        resumed=resumed,
        processed=processed,
        diagnostics=worker.diagnostics,
        calls=len(meter.ids) - start,
        stop=stop,
        model={"trouble": meter.trouble, "answered": meter.answered},
        **status(db),
    )


def sync_sec(db, meter, contact):
    home = LIVE.parent / "annual"
    errors = {}
    if source_issues(home / "sec", anchors(db)):
        manifest = recover_catalog(db, contact)
        prepare(db, home / "sec", {"companies": {}}, manifest=manifest)
        errors = {key: r["status"] for key, r in manifest["companies"].items() if r["status"] != "saved"}
        if set(errors.values()) & (UNREACHED | {"http_403", "http_429", "http_503"}):
            return errors
    else:
        manifest = json.loads((home / "sec" / "manifest.json").read_text(encoding="utf-8"))
    folder = Path(str(db.path) + ".filings") / "tracking"
    with httpx.Client(
        timeout=40, trust_env=False, headers={"User-Agent": f"NewsControlRoom student project {contact}"}
    ) as raw_client:
        client = annual_client(raw_client, home)
        report = scan(folder, manifest, client)
        results = report["results"]
        if not any(r["status"] in ("http_403", "http_429", "http_503") for r in results.values()):
            apply_scan(home, folder, report, client, service=True, model=meter)
    return {key: row["status"] for key, row in results.items()} | errors


@contextmanager
def available_index(db):
    try:
        index = FilingIndex(db, model=MODEL, dimension=DIM)
    except (ChromaError, IndexUnavailable, ValueError, OSError):
        yield None
        return
    with closing(index):
        yield index


def ready_backlog(db, now=None):
    """Only rows claimable now justify another immediate batch."""
    at = stamp(now)
    with db.transaction() as c:
        return (
            c.execute(
                """SELECT 1 FROM articles WHERE published_at<=? AND (
            (state='pending' AND (next_try_at IS NULL OR next_try_at<=?))
            OR (state='processing' AND lease_until<=?)) LIMIT 1""",
                (at, at, at),
            ).fetchone()
            is not None
        )


def index_summary(check):
    """Count companies, not rows. One broken version keeps its whole company pending."""
    rows = check.get("rows", [])
    present = {r["company"].upper() for r in rows}
    broken = {r["company"].upper() for r in rows if r["state"] != "ready"}
    return {"at": stamp(), "state": check["status"], "ready": len((present - broken) & COMPANIES.keys())}


def run(
    db,
    meter,
    companies,
    *,
    rounds,
    jobs,
    interval,
    output,
    contact=None,
    trial=False,
    sleep=time.sleep,
    feeds_factory=Collectors,
):
    report = {
        "start": stamp(),
        "scope": "trial" if trial else "service",
        "companies": companies,
        "cap": meter.cap,
        "cycles": [],
        "filing_checks": {},
        "requests": meter.ids,
    }
    offset = 0
    checked = None
    next_poll = 0
    window = None
    unreached = False
    # The bounded trial keeps its original five feeds so earlier runs stay comparable.
    filings = () if trial or not company_filings.sources(db, companies) else companies
    with feeds_factory(db, include_facts=True, companies=filings, contact=contact) as feeds:
        number = 0
        while rounds is None or number < rounds:
            storage_policy.check_space(db.path.parent)
            storage_policy.check_usage(db.path)
            number += 1
            maintenance = {}
            # Kept separately from the rolling 100 cycles. Never copy from the previous worker.
            checks = report["filing_checks"]
            now = time_of()
            current = meter.settings.window(now)[0]
            # A Mac's steady clock stands still while it sleeps. The wall clock counts those hours too.
            due = current != window or not timedelta() <= now - checked < CHECK_EVERY
            window = current
            if due:
                checked = now
            if contact and (due or unreached):
                try:
                    with meter.maintenance():
                        maintenance["sec"] = sync_sec(db, meter, contact)
                except (
                    Problem,
                    ValueError,
                    OSError,
                    KeyError,
                    httpx.HTTPError,
                    ChromaError,
                    IndexUnavailable,
                ) as exc:
                    maintenance["sec_error"] = type(exc).__name__
                checks["sec"] = {
                    "at": stamp(),
                    "results": maintenance.get("sec", {}),
                    "error": maintenance.get("sec_error"),
                }
                # Without a connection nothing was asked. Try again next round, not in six hours.
                unreached = bool(UNREACHED & set(maintenance.get("sec", {}).values()))
            with db.batch_connection(), available_index(db) as index:
                if index is None:
                    maintenance["index"] = "unavailable"
                    checks["index"] = {"at": stamp(), "state": "unavailable", "ready": 0}
                elif due:
                    # Trial must never rebuild an index or spend any model budget on it.
                    with meter.maintenance():
                        # Leave one news job in the process cap, not in the separate setup allowance.
                        free = max(0, meter.left() - 11 - len(companies))
                        check = repair(
                            index,
                            None if trial else meter.embed_batch,
                            budget=0 if trial else min(20, free, meter.room()),
                        )
                    checks["index"] = index_summary(check)
                    maintenance["index"] = check["status"]
                    maintenance["repair_calls"] = check["attempts"]
                    if trial and (check["status"] != "ready" or len(check["rows"]) != 10):
                        raise Problem("trial_index_incomplete")
                elif checks.get("index", {}).get("state") == "unavailable" or (
                    "sec" in maintenance and not unreached
                ):
                    # A reopened index or SEC retry can change the evidence between scheduled repairs.
                    # Recheck locally. Never spend an extra embedding allowance on a status update.
                    check = repair(index, None, budget=0)
                    checks["index"] = index_summary(check)
                    maintenance["index"] = check["status"]
                    maintenance["repair_calls"] = 0
                poll = trial or time.monotonic() >= next_poll
                item = cycle(
                    db,
                    feeds if poll else None,
                    meter,
                    index,
                    companies,
                    jobs=jobs,
                    offset=offset,
                    feed_timeout=None if trial else 3,
                )
            if poll:
                next_poll = time.monotonic() + interval
            item["poll"] = poll
            offset += len(item["processed"])
            if meter.purpose is not None:
                item["budget"] = meter.snapshot()
            item["maintenance"] = maintenance
            item["number"] = number
            report["cycles"].append(item)
            report["cycles"] = report["cycles"][-100:]
            # The ledger keeps every call. An endless run must not grow this file forever.
            report["requests"] = meter.ids[-5000:]
            report["end"] = stamp()
            record(output, report)
            print(
                "Cycle",
                number,
                "feeds",
                dict(Counter(v["status"] for v in item["sources"].values())),
                "articles",
                item["articles"],
                "events",
                item["events"],
                "matches",
                item["matches"],
                "requests",
                len(meter.ids),
                "stop",
                item["stop"],
                flush=True,
            )
            if rounds == number or meter.left() < 11 + len(companies):
                break
            if not trial and item["stop"] == "batch" and ready_backlog(db):
                continue
            sleep(interval if poll else max(0, next_poll - time.monotonic()))
            next_poll = 0
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="Two rounds in a fresh trial folder")
    mode.add_argument("--service", action="store_true", help="Use the prepared live database")
    p.add_argument("--sync", action="store_true", help="Check SEC on start and every six hours")
    p.add_argument("--rounds", type=int, help="Service runs until interrupted or capped by default")
    p.add_argument("--budget", type=int, default=200)
    p.add_argument("--daily", action="store_true", help="No process cap. The daily allowance applies")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--retry", type=int, help="Only retry this failed match_id (up to two calls)")
    args = p.parse_args(argv)
    if args.live and (
        args.sync
        or args.daily
        or args.retry is not None
        or args.rounds is not None
        or args.jobs != 4
        or args.budget != 200
    ):
        p.error("Use --live alone")
    if (
        not 1 <= args.jobs <= 50
        or not 1 <= args.budget <= 5000
        or (args.rounds is not None and args.rounds < 1)
    ):
        p.error("Invalid jobs, budget or rounds")
    if args.retry is not None and (args.retry < 1 or args.sync or args.budget < 2):
        p.error("Expected positive match id, no sync, at least two slots")
    tag = time_of().strftime("%Y%m%dT%H%M%S%fZ")
    folder = LIVE.parent / "check65" / tag
    with exclusive(LIVE.parent / "check65" / "trial" if args.live else LIVE):
        if args.live:
            from .repair_trial import clone

            db = clone(folder)
            if status(db)["articles"] or status(db)["events"]:
                raise Problem("expected_empty_trial")
            output = folder / "report.json"
        else:
            if not LIVE.exists():
                raise Problem("prepare_annual_setup_first")
            db = Database(LIVE)
            output = LIVE.parent / "worker.json"
        with db.transaction() as c:
            registered = tuple(
                row[0] for row in c.execute("SELECT company_id FROM companies ORDER BY company_id")
            )
        companies = TRIAL if args.live else registered
        if not companies or not set(companies) <= set(registered):
            raise Problem("prepare_annual_setup_first")
        if args.retry is not None:
            targets = failed_targets(db, after_id=args.retry - 1, limit=1)
            if not targets or targets[0].match_id != args.retry:
                raise Problem("no_current_failure")
            with available_index(db) as index:
                if index is None:
                    raise Problem("index_unavailable")
                result = retry_failed(
                    db,
                    targets[0],
                    index=index,
                    settings=live_client().settings,
                    match_version=SERVICE_VERSION,
                )
                print("Recovery", args.retry, result.state)
                return int(result.state not in ("done", "held"))
        contact = None
        if args.sync:
            contact = saved_contact() or secret("SEC contact email: ")
            if not re.fullmatch(EMAIL, contact):
                raise Problem("invalid_contact")
        cap = 56 if args.live else None if args.daily else args.budget
        if cap is not None and cap < 11 + len(companies):
            raise Problem("budget_too_small")
        print("Report", output, "maximum requests", cap or "daily allowance", flush=True)
        meter = Meter(
            live_client().settings,
            Database(LIVE) if args.live else db,
            cap,
            purpose=None if args.live else "auto",
        )
        if args.daily:
            # Free check, so the first round already knows whether the key works.
            with suppress(RngdError):
                meter.check_models()
        report = run(
            db,
            meter,
            companies,
            rounds=2 if args.live else args.rounds,
            jobs=2 if args.live else args.jobs,
            interval=60,
            output=output,
            contact=contact,
            trial=args.live,
        )
        if args.live:
            counts = report["cycles"][-1]["matches"]
            if len(report["cycles"]) < 2 or not (counts.get("direct") or counts.get("indirect")):
                print("Trial needs review")
                return 1
    return 0


def cli(argv=None):
    try:
        return main(argv)
    except KeyboardInterrupt:
        print("Worker stopped")
        return 0
    except (Problem, RngdError, storage_policy.StorageFull, storage_policy.UsageBlocked) as exc:
        print("Worker stopped", str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(cli())
