"""Poll the SEC annual submission feed, not news. Check mode never sends model requests."""

import argparse
import json
import re
import time
from datetime import date
from pathlib import Path

import httpx

from .db import LIVE, stamp, time_of
from .sec_annual import (
    COMPANIES,
    HOME,
    UNCHANGED_ITEMS,
    Problem,
    annual_client,
    download,
    record,
    secret,
    url_for,
)

# No connection was made, so the other companies would only wait for the same answer.
UNREACHED = {"ConnectError", "ConnectTimeout"}


def annual_rows(key, doc, at):
    if key not in doc["tickers"] or int(doc["cik"]) != COMPANIES[key]:
        raise Problem("wrong_company")
    fields = doc["filings"]["recent"]
    found = {}
    for form, number, when, period, name in zip(
        *(
            fields[n]
            for n in ("form", "accessionNumber", "acceptanceDateTime", "reportDate", "primaryDocument")
        ),
        strict=True,
    ):
        if form not in ("10-K", "10-K/A") or time_of(when) > at:
            continue
        if date.fromisoformat(period) > time_of(when).date():
            raise Problem("bad_period")
        item = {
            "form": form,
            "ticker": key,
            "cik": COMPANIES[key],
            "number": number,
            "accepted": stamp(when),
            "period": period,
            "name": name,
            "url": url_for(key, number, name),
        }
        if found.setdefault(number, item) != item:
            raise Problem("conflicting_accession")
    return sorted(found.values(), key=lambda r: (r["accepted"], r["form"], r["number"]))


def observe(key, rows, baseline, prior, at):
    """Merge the overlapping window by accession, including late arrivals at a tied time."""
    by_id = {r["number"]: r for r in rows}
    anchor = baseline["number"]
    if anchor not in by_id or (prior and prior["last_id"] not in by_id):
        raise Problem("history_gap")
    if by_id[anchor]["form"] != "10-K" or any(
        by_id[anchor][f] != baseline[f] for f in ("ticker", "cik", "period", "url", "accepted")
    ):
        raise Problem("baseline_changed")
    known = dict(prior.get("entries", {}))
    added = []
    for r in rows:
        if r["period"] < baseline["period"]:
            continue
        num = r["number"]
        if num in known:
            if any(known[num][field] != value for field, value in r.items()):
                raise Problem("changed_accession")
            continue
        known[num] = r.copy()
        added.append(num)
    originals = {}
    for entry in known.values():
        if (
            entry["form"] == "10-K"
            and originals.setdefault(entry["period"], entry["number"]) != entry["number"]
        ):
            raise Problem("ambiguous_original")
    for r in known.values():
        source = originals.get(r["period"])
        if not source or known[source]["accepted"] > r["accepted"]:
            raise Problem("missing_original")
        r["original"] = source
        r["doc_id"] = key.lower() + "-" + source
        if r["form"] == "10-K/A" and r["number"] in UNCHANGED_ITEMS.get((key, source), set()):
            r["state"] = "reviewed_unchanged"
        elif r["number"] == anchor:
            r.setdefault("state", "baseline")
        else:
            r.setdefault("state", "pending")
    latest = max(known.values(), key=lambda x: (x["accepted"], x["number"]))
    return {
        "baseline": anchor,
        "last_id": latest["number"],
        "through": latest["accepted"],
        "checked": stamp(at),
        "entries": known,
    }, added


def scan(folder, manifest, client, *, pause=time.sleep, at=None, keys=None):
    folder = Path(folder)
    at = at or time_of()
    results = {}
    for key in keys or COMPANIES:
        path = folder / (key + ".json")
        try:
            prior = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            base = manifest["companies"][key]
            if base["status"] != "saved":
                raise Problem("baseline_missing")
            pause(1)
            doc = json.loads(
                download(client, f"https://data.sec.gov/submissions/CIK{COMPANIES[key]:010d}.json")
            )
            rows = annual_rows(key, doc, at)
            state, added = observe(key, rows, base, prior, at)
            record(path, state)
            results[key] = {
                "status": "ok",
                "observed": len(rows),
                "added": added,
                "pending": [n for n, r in state["entries"].items() if r["state"] == "pending"],
                "through": state["through"],
            }
        except (Problem, httpx.HTTPError, KeyError, ValueError, TypeError, OSError) as exc:
            code = str(exc) if isinstance(exc, Problem) else type(exc).__name__
            results[key] = {"status": code}
            if code in ("http_403", "http_429", "http_503") or code in UNREACHED:
                break
    return {"utc": stamp(at), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Two real metadata rounds only")
    mode.add_argument("--sync", action="store_true", help="Apply one scan and index eligible changes")
    mode.add_argument("--watch", action="store_true", help="Continue every six hours until interrupted")
    parser.add_argument("--service", action="store_true")
    args = parser.parse_args()
    home = LIVE.parent / "annual" if args.service else HOME
    manifest = json.loads((home / "sec" / "manifest.json").read_text(encoding="utf-8"))
    dbfile = LIVE if args.service else home / "trial.sqlite3"
    if not args.check and not dbfile.exists():
        raise Problem("run_annual_setup_first")
    folder = home / "check-watch" if args.check else Path(str(dbfile) + ".filings") / "tracking"
    contact = secret("SEC contact email: ")
    if not re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", contact):
        raise Problem("invalid_contact")
    failed = False
    model = None
    if args.watch:
        # Do not block on a keyboard prompt hours into an unattended poller.
        from .annual_setup import live_client

        model = live_client(service=True) if args.service else live_client()
    cycle = 0
    with httpx.Client(
        timeout=40, trust_env=False, headers={"User-Agent": f"NewsControlRoom student project {contact}"}
    ) as raw_client:
        client = annual_client(raw_client, home)
        while True:
            cycle += 1
            report = scan(folder, manifest, client)
            results = report["results"]
            stopped = len(results) != len(COMPANIES) or any(
                x["status"] in ("http_403", "http_429", "http_503") for x in results.values()
            )
            if not args.check and not stopped:
                from .annual_sync import apply_scan

                model = apply_scan(home, folder, report, client, service=args.service, model=model)
                stopped = report.get("stopped", False)
            report["finished"] = stamp()
            out = folder / ("round-" + time_of().strftime("%Y%m%dT%H%M%S%fZ") + ".json")
            record(out, report)
            print(out, {k: v["status"] for k, v in results.items()}, flush=True)
            failed = failed or stopped or any(r["status"] != "ok" for r in results.values())
            if stopped or args.sync or (args.check and cycle >= 2):
                return int(failed)
            time.sleep(60 if args.check else 21600)


if __name__ == "__main__":
    raise SystemExit(main())
