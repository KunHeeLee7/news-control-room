"""Bounded SEC 10-K discovery. No credentials on disk or command line."""

import argparse
import hashlib
import json
import os
import re
import time
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from dotenv import dotenv_values

from . import rngd
from .db import LIVE, stamp, time_of
from .sec_wait import SecClient
from .supply_audit import COMPANIES

HOME = LIVE.parent / "check63"
CONTACT = "SEC_CONTACT_EMAIL"
EMAIL = r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
NAMES = {
    "AAPL": ("애플", "Apple", ["Apple Inc."]),
    "MSFT": ("마이크로소프트", "Microsoft", ["Microsoft Corporation"]),
    "NVDA": ("엔비디아", "NVIDIA", ["NVIDIA Corporation"]),
    "AMZN": ("아마존", "Amazon", ["Amazon.com"]),
    "GOOGL": ("알파벳", "Alphabet", ["GOOG", "Google", "구글"]),
    "META": ("메타", "Meta Platforms", ["Facebook", "페이스북"]),
    "TSLA": ("테슬라", "Tesla", ["Tesla Motors"]),
    "AMD": ("AMD", "Advanced Micro Devices", ["에이엠디"]),
    "AVGO": ("브로드컴", "Broadcom", ["Broadcom Inc."]),
    "NFLX": ("넷플릭스", "Netflix", ["Netflix Inc."]),
}


class Problem(Exception):
    pass


def secret(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt).strip()


def saved_contact():
    """SEC asks automated clients for a contact. The local value goes to SEC only, never to a log."""
    values = dotenv_values(rngd.ENV_FILE, interpolate=False, encoding="utf-8-sig")
    return (os.environ.get(CONTACT, values.get(CONTACT)) or "").strip()


def save(file, data):
    file.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=file.parent) as tmp:
        part = Path(tmp) / "partial"
        part.write_bytes(data)
        os.replace(part, file)


def record(file, obj):
    save(file, json.dumps(obj, indent=2, ensure_ascii=False).encode())


def url_for(key, number, name):
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", number, re.ASCII) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,149}\.html?", name, re.IGNORECASE
    ):
        raise Problem("invalid_path")
    return f"https://www.sec.gov/Archives/edgar/data/{COMPANIES[key]}/{number.replace('-', '')}/{name}"


# Reviewed explanatory notes only. Never generalize to other amendments or periods.
UNCHANGED_ITEMS = {
    ("TSLA", "0001628280-26-003952"): {"0001104659-26-053166"},
    ("AMD", "0000002488-26-000018"): {"0000002488-26-000021"},
}


def candidates(key, doc, at):
    if int(doc["cik"]) != COMPANIES[key] or key not in doc["tickers"]:
        raise Problem("wrong_company")
    table = doc["filings"]["recent"]
    rows = []
    amendments = {}
    for form, when, number, name, period in zip(
        *(
            table[k]
            for k in ("form", "acceptanceDateTime", "accessionNumber", "primaryDocument", "reportDate")
        ),
        strict=True,
    ):
        if form not in ("10-K", "10-K/A") or time_of(when) > at:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period) or period > stamp(when)[:10]:
            raise Problem("invalid_period")
        if form == "10-K/A":
            amendments.setdefault(period, set()).add(number)
            continue
        rows.append(
            {
                "ticker": key,
                "cik": COMPANIES[key],
                "number": number,
                "name": name,
                "period": period,
                "accepted": stamp(when),
                "url": url_for(key, number, name),
            }
        )
    for row in rows:
        related = amendments.get(row["period"], set())
        row["amendments"] = sorted(related)
        row["amendment"] = bool(related - UNCHANGED_ITEMS.get((key, row["number"]), set()))
    return sorted(rows, key=lambda r: (r["accepted"], r["number"]), reverse=True)


def annual_client(client, home):
    return SecClient(client, home, clock=time_of, error=lambda code, until: Problem(code))


def download(client, url):
    with client.stream("GET", url, follow_redirects=False) as r:
        if r.status_code != 200:
            raise Problem(f"http_{r.status_code}")
        raw = bytearray()
        for piece in r.iter_bytes(chunk_size=65536):
            raw.extend(piece)
            if len(raw) > 32_000_000:
                raise Problem("oversize")
        if not raw:
            raise Problem("empty")
        return bytes(raw)


def catalog(path):
    """Ignore unreadable cache entries. A catalog alone never proves a download is usable."""
    try:
        items = json.loads(path.read_bytes())["companies"]
        return {k: v for k, v in items.items() if isinstance(v, dict)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def valid_entry(key, info, anchor=None):
    try:
        return (
            info["ticker"] == key
            and info["cik"] == COMPANIES[key]
            and info["url"] == url_for(key, info["number"], info["name"])
            and not info["amendment"]
            and not set(info["amendments"]) - UNCHANGED_ITEMS.get((key, info["number"]), set())
            and isinstance(info["accepted"], str)
            and stamp(info["accepted"]) == info["accepted"] <= stamp()
            and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", info["period"])
            and time_of(info["period"] + "T00:00:00Z") <= time_of(info["accepted"])
            and re.fullmatch("[a-f0-9]{64}", info["sha256"]) is not None
            and (anchor is None or anchor == (info["url"], info["accepted"]))
        )
    except (Problem, KeyError, TypeError, ValueError, AttributeError):
        return False


def raw_issue(folder, row):
    try:
        data = (folder / (row["sha256"] + ".htm")).read_bytes()
    except FileNotFoundError:
        return "raw_missing"
    except OSError:
        return "raw_unreadable"
    return None if hashlib.sha256(data).hexdigest() == row["sha256"] else "raw_changed"


def source_issues(folder, anchors=None):
    rows = catalog(folder / "manifest.json")
    issues = {}
    for key in COMPANIES:
        row = rows.get(key, {})
        if not valid_entry(key, row, (anchors or {}).get(key)):
            issues[key] = "manifest_missing_or_invalid"
        elif issue := raw_issue(folder, row):
            issues[key] = issue
        elif row.get("status") != "saved":
            issues[key] = "download_incomplete"
    return issues


def capture(folder, contact, *, transport=None, pause=time.sleep, accept=None, anchors=None):
    if not re.fullmatch(EMAIL, contact):
        raise Problem("invalid_contact")
    at = time_of()
    cached = {}
    # An interrupted first run leaves only the progress file. Its checked downloads count too.
    for prior in (folder / "progress.json", folder / "manifest.json"):
        for key, row in catalog(prior).items():
            if key in COMPANIES and valid_entry(key, row, (anchors or {}).get(key)):
                cached[key] = row
    report = {"utc": stamp(at), "requests": 0, "companies": {}}
    stop = False
    with httpx.Client(
        timeout=40,
        trust_env=False,
        transport=transport,
        headers={"User-Agent": f"NewsControlRoom student project {contact}"},
    ) as raw_client:
        client = annual_client(raw_client, folder.parent if folder.name == "sec" else folder)

        def fetch(url):
            pause(1)
            try:
                return download(client, url)
            finally:
                report["requests"] = client.requests

        for key, cik in COMPANIES.items():
            entry = {"status": "not_requested", "skipped": []}
            report["companies"][key] = entry
            old = cached.get(key, {})
            anchor = (anchors or {}).get(key)
            # Service restarts keep the registered baseline. New annuals belong to sec_watch.
            if anchors is not None and old:
                entry.update(old, skipped=[])
                if not raw_issue(folder, old):
                    entry.update(status="saved", reused=True)
                    continue
                entry["status"] = "not_requested"
            if not stop:
                try:
                    if anchors is not None and old:
                        choices = [old]
                    else:
                        doc = json.loads(fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
                        choices = candidates(key, doc, at)
                    if anchor:
                        choices = [r for r in choices if (r["url"], r["accepted"]) == anchor]
                        if not choices:
                            raise Problem("baseline_unavailable")
                    entry["available"] = len(choices)
                    entry["status"] = "no_valid_annual"
                    for row in choices[:3]:
                        if row["amendment"]:
                            entry["skipped"].append([row["number"], "amended_review"])
                            continue
                        try:
                            digest = old.get("sha256", "")
                            raw = None
                            if (
                                re.fullmatch("[a-f0-9]{64}", digest)
                                and old.get("url") == row["url"]
                                and (folder / (digest + ".htm")).is_file()
                            ):
                                buf = (folder / (digest + ".htm")).read_bytes()
                                if hashlib.sha256(buf).hexdigest() == digest:
                                    raw = buf
                            entry["reused"] = raw is not None
                            if raw is None:
                                raw = fetch(row["url"])
                            if b"<html" not in raw[:10000].lower():
                                raise Problem("not_html")
                            if accept:
                                accept(raw, row)
                        except Problem as exc:
                            if str(exc).startswith("http_") and str(exc) != "http_404":
                                raise
                            entry["skipped"].append([row["number"], str(exc)])
                            continue
                        digest = hashlib.sha256(raw).hexdigest()
                        if anchors is not None and old and digest != old["sha256"]:
                            raise Problem("changed_original")
                        if not entry["reused"]:
                            save(folder / (digest + ".htm"), raw)
                        entry.update(
                            row, status="saved", sha256=digest, size=len(raw), reused=entry["reused"]
                        )
                        break
                except Problem as exc:
                    entry["status"] = str(exc)
                    stop = str(exc) in ("http_403", "http_429", "http_503")
                except (ValueError, KeyError, TypeError, OSError, httpx.HTTPError) as exc:
                    entry["status"] = type(exc).__name__
            print(key, entry["status"], entry.get("period", ""), entry.get("size", ""), flush=True)
            if client.requests:
                record(folder / "progress.json", report)
    # A local refusal must not replace a good baseline with an empty pass.
    if client.requests or all(r["status"] == "saved" for r in report["companies"].values()):
        record(folder / "progress.json", report)
        record(folder / "manifest.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", required=True)
    args = parser.parse_args()
    if args.fetch:
        from .annual_parts import extract

        report = capture(HOME / "sec", secret("SEC contact email: "), accept=extract)
        print("SEC requests", report["requests"])
        return int(any(v["status"] != "saved" for v in report["companies"].values()))


if __name__ == "__main__":
    # Keep the parser and the CLI on the same Problem class when launched via -m.
    from .sec_annual import main as cli  # noqa: PLW0406

    raise SystemExit(cli())
