"""Opt-in, aggregate-only TickerTick supply experiment. Never starts an app worker."""

import argparse
import asyncio
import itertools
import json
import os
import sqlite3
from collections import Counter
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

from filelock import FileLock, Timeout

from .db import LIVE, stamp, time_of
from .rss_events import EventIndex, Mark, evidence, load_filings, mark, token
from .rss_rights import rights
from .rss_screen import screen
from .rss_tick import BATCH, INTERVAL, QUERIES, collect

ET = ZoneInfo("America/New_York")
HOME = Path(__file__).resolve().parents[1] / "data/rss-trial"
CHANNELS = frozenset(QUERIES)
RETENTION = timedelta(hours=50)
TOLERANCE = INTERVAL + timedelta(minutes=1)
BOUNDARIES = (570, 630, 690, 750, 810, 870, 930, 960)


def _clock(minutes):
    return f"{minutes // 60:02}:{minutes % 60:02}"


def _slot(value, day):
    when = time_of(value).astimezone(ET)
    if when.date() != day:
        return None
    minute = when.hour * 60 + when.minute
    if BOUNDARIES[0] <= minute < BOUNDARIES[-1]:
        return (minute - BOUNDARIES[0]) // 60
    return -1  # same calendar day, outside regular hours


def day_counts(records, day):
    """Calendar bins, never an exchange schedule or proof of continuous coverage."""

    def bucket(target):
        return {
            "target": target,
            "published": 0,
            "first_seen": 0,
            "live_received": 0,
            "display_eligible": 0,
        }

    total = bucket(100)
    windows = {}
    for start, end in itertools.pairwise(BOUNDARIES):
        windows[f"{_clock(start)}-{_clock(end)}"] = bucket(5 if end - start == 30 else 10)
    bins = list(windows.values())
    for record in records:
        for key, value in (("published", record["published"]), ("first_seen", record["seen"])):
            slot = _slot(value, day)
            if slot is None:
                continue
            for group in [total] if slot == -1 else [total, bins[slot]]:
                group[key] += 1
                if key == "first_seen" and record["origin"] == "live":
                    group["live_received"] += 1
    return {"day": total, "windows": windows}


def _observed(records, polls, day):
    if not polls:
        return None
    counts = day_counts(records, day)
    for i, window in enumerate(counts["windows"].values()):
        sample = [p for p in polls if _slot(p["at"], day) == i]
        window["measured_polls"] = len(sample)
        window["coverage"] = "partial" if sample else "unobserved"
        if not sample:
            # A later snapshot may contain earlier publications, never a live receipt.
            window["first_seen"] = window["live_received"] = None
            if not window["published"]:
                window["published"] = None
    return counts


def _encode(item):
    return {**asdict(item), "published": stamp(item.published)}


def _decode(row):
    return Mark(**{**row, "published": time_of(row["published"])})


def _page_stats(page, previous, now):
    if page.error:
        return {
            "error": page.error,
            "status": page.status,
            "received": page.received if page.rejected else None,
            "valid": None,
            "rejected": page.rejected,
        }
    ids = {token(row.id) for row in page.stories}
    gap = previous is not None and now - time_of(previous["at"]) > TOLERANCE
    saturated = page.received == BATCH
    overlap = len(ids.intersection(previous["ids"])) if previous else None
    return {
        "error": None,
        "status": page.status,
        "received": page.received,
        "valid": len(page.stories),
        "rejected": page.rejected,
        "overlap": overlap,
        "full_page": saturated,
        "possible_gap": gap or (saturated and not overlap),
        "baseline": previous is None,
    }


def evaluate(state, pages, now, *, filings=None):
    """Rebuild short-lived fingerprints and update counters only on measured channels."""
    at = time_of(now)
    since = stamp(at - RETENTION)
    previous = {k: v for k, v in state.get("previous", {}).items() if v["at"] >= since}
    stats = {k: _page_stats(p, previous.get(k), at) for k, p in pages.items()}
    good = [key for key in QUERIES if not pages[key].error]
    # Keep revisions in arrival order, even for backfilled stories.
    history = [_decode(m) for m in state.get("marks", []) if m["published"] >= since]
    index = EventIndex(history)
    signatures = {(m.story_id, m.address, m.headline) for m in history}
    records = [row for row in state.get("records", []) if row["seen"] >= since]
    events, origins, proofs = Counter(), Counter(), Counter()
    items = []
    versions = {}
    addresses = set()
    for key in good:
        selected = Counter()
        local = set()
        for story in pages[key].stories:
            if not rights(key, story, enabled=CHANNELS).aggregate:
                selected["blocked"] += 1
                continue
            if story.published < at - RETENTION or story.published > at:
                selected["outside_window"] += 1
                continue
            decision = screen(story.title)
            selected[decision.kind] += 1
            m = mark(story)
            local.add(m.address)
            versions.setdefault(m.story_id, set()).add((m.address, m.headline, m.published))
            if decision.kind == "candidate":
                items.append((story.published, key, m, story))
        stats[key].update(
            selection=dict(selected), unique_urls=len(local), additional_urls=len(local - addresses)
        )
        addresses.update(local)
    # If the two queries disagree on the same ID, neither version proves a new event.
    for _, key, m, story in sorted(items, key=lambda row: row[:2]):
        if len(versions[m.story_id]) > 1:
            events["conflict_review"] += 1
            continue
        m = replace(m, group=token(m.group) if m.group else None)
        identity = (m.story_id, m.address, m.headline)
        if identity in signatures:
            events["repeat"] += 1
            continue
        event = index.observe(m)
        events[event] += 1
        history.append(m)
        signatures.add(identity)
        if event != "new":
            continue
        if not previous.get(key):
            origin = "initial"
        elif stats[key]["possible_gap"]:
            origin = "recovery"
        elif story.published <= time_of(previous[key]["at"]):
            origin = "backfill"
        else:
            origin = "live"
        origins[origin] += 1
        if filings is not None:
            proofs[evidence(story, filings, at)] += 1
        records.append({"published": stamp(story.published), "seen": stamp(at), "origin": origin})
    for key in good:
        previous[key] = {"at": stamp(at), "ids": [token(s.id) for s in pages[key].stories]}
    state.update(previous=previous, marks=[_encode(m) for m in history], records=records)
    status = "ok" if len(good) == len(QUERIES) else "partial" if good else "unmeasured"
    brief = {
        "at": stamp(at),
        "status": status,
        "counts": {k: stats[k]["valid"] for k in QUERIES},
        "missing_or_gap": any(row.get("possible_gap", True) for row in stats.values()),
        "origins": dict(origins) if good else None,
    }
    state["polls"] = [row for row in state.get("polls", []) if row["at"] >= since] + [brief]
    days = {}
    # Retain daily counters across midnight. No observations means null, not zero.
    today = at.astimezone(ET).date()
    for day in (today - timedelta(days=1), today):
        polls = [p for p in state["polls"] if _slot(p["at"], day) is not None]
        measured = [p for p in polls if p["status"] != "unmeasured"]
        days[day.isoformat()] = {
            "measured_polls": len(measured),
            "attempted_polls": len(polls),
            "gaps": sum(p["missing_or_gap"] for p in polls),
            "observed": _observed(records, measured, day),
        }
    return {
        "at": stamp(at),
        "status": status,
        "channels": stats,
        "unique_urls": len(addresses) if good else None,
        "events": dict(events) if good else None,
        "origins": brief["origins"],
        "filing_matches": dict(proofs) if filings is not None and good else None,
        "candidates_new": events["new"] if good else None,
        "display_eligible": 0 if good else None,
        "actual_displayed": None,
        "days_et": days,
        "target_status": "unverified",
    }


def _save(path, value):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


async def once(folder=HOME, *, clock=time_of, transport=None, database=LIVE, resume=False):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "state.json"
    with FileLock(folder / "trial.lock", timeout=0):
        state = json.loads(path.read_text("utf8")) if path.exists() else {"version": 1}
        if (
            not isinstance(state, dict)
            or state.get("version") != 1
            or (path.exists() and not isinstance(state.get("next_at"), str))
            or not isinstance(state.get("previous", {}), dict)
            or any(not isinstance(state.get(k, []), list) for k in ("records", "marks", "polls"))
            or type(state.get("blocked", False)) is not bool
        ):
            raise ValueError("bad state")
        start = time_of(clock())
        if state.get("blocked") and not resume:
            return {"status": "denied", "at": stamp(start)}
        if "next_at" in state and start < time_of(state["next_at"]):
            return {"status": "wait", "at": stamp(start), "next_at": state["next_at"]}
        # A crash after the first request cannot cause an immediate re-poll.
        state["next_at"] = stamp(start + INTERVAL)
        _save(path, state)
        pages = await collect(transport=transport, clock=clock)
        now = time_of(clock())
        until = max([now + INTERVAL] + [page.retry_at for page in pages.values() if page.retry_at])
        state.update(next_at=stamp(until), blocked=any(p.status in (401, 403) for p in pages.values()))
        _save(path, state)
        filings = None
        check = "absent"
        if database is not None and database.is_file() and any(not p.error for p in pages.values()):
            try:
                filings = load_filings(database, now)
                check = "read_only"
            except (sqlite3.Error, OSError, ValueError):
                check = "unavailable"
        result = evaluate(state, pages, now, filings=filings)
        result.update(next_at=stamp(until), blocked=state["blocked"], filing_source=check)
        state["latest"] = result
        _save(path, state)
        _save(folder / "latest.json", result)
        return result


async def run(cycles, *, resume=False, clock=time_of, sleep=asyncio.sleep, **options):
    incomplete = False
    for i in range(cycles):
        report = await once(resume=resume and i == 0, clock=clock, **options)
        print(json.dumps(report, ensure_ascii=True), flush=True)
        if report["status"] in ("wait", "denied") or report["blocked"]:
            return 2
        incomplete |= report["status"] != "ok"
        if i + 1 < cycles:
            delay = (time_of(report["next_at"]) - time_of(clock())).total_seconds()
            # No unattended retry of hard failures or of an extended Retry-After.
            if report["status"] == "unmeasured" or delay > INTERVAL.total_seconds() + 1:
                return 2
            await sleep(max(0, delay))
    return int(incomplete)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--live", action="store_true", help="contact TickerTick only")
    parser.add_argument("--cycles", type=int, default=1, help="1-288, at least five minutes apart")
    parser.add_argument("--resume", action="store_true", help="after resolving a provider denial")
    opts = parser.parse_args(argv)
    if not opts.live or not 1 <= opts.cycles <= 288:
        parser.error("--live and 1 to 288 cycles required")
    try:
        return asyncio.run(run(opts.cycles, resume=opts.resume))
    except (Timeout, OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        print("State or lock unavailable. Stop and check data/rss-trial.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
