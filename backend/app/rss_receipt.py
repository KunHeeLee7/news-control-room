"""Bounded local RSS evidence. No payloads, publisher identifiers or transport headers."""

import json
from datetime import timedelta
from uuid import uuid4

from .db import stamp
from .rss_sources import SOURCES


def outcome(key, report):
    """Only this attempt counts. A healthy conditional request is not a new sample."""
    status = report["status"]
    if status != "received":
        return status
    counts = report.get("counts")
    if report.get("http_status") != 200 or not counts or not counts["unique"]:
        return "empty"
    if report.get("rejected"):
        return "partial"
    if key == "cdw" and not counts["bodies"]:
        return "no_body"
    if key == "cdw" and counts["bodies"] != counts["unique"]:
        return "partial_body"
    return "verified"


def _write(path, value):
    # Keep the temporary name short even when the Windows checkout is nested.
    tmp = path.parent / f"{uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def record_edition(cache, counts):
    """Keep a single aggregate sample. Waiting cannot replace real reception evidence."""
    if not counts["received"]:
        return
    folder = cache.path.parent / "checks"
    folder.mkdir(exist_ok=True)
    _write(folder / "edition.latest.json", counts)


def record(cache, key, report, now):
    """Called after commit, under the same publisher lock. Cache totals are not arrival counts."""
    if key not in SOURCES:
        raise ValueError("unregistered")
    with cache.transaction(write=False) as c:
        stored, recent = c.execute(
            """SELECT COUNT(*), COUNT(CASE WHEN published>? THEN 1 END)
               FROM items WHERE source=? AND published>? AND published<=?""",
            (stamp(now - timedelta(days=1)), key, stamp(now - timedelta(days=7)), stamp(now)),
        ).fetchone()
    counts = report["counts"]
    receipt = {
        "checked_at": stamp(now),
        "next_at": report["next_at"],
        "outcome": outcome(key, report),
        "http_status": report["http_status"],
        # HTTP codes are already numeric. Do not persist arbitrary exception strings.
        "transport_error": report.get("error")
        if report.get("error")
        in {
            "network",
            "timeout",
            "redirect",
            "unsupported_encoding",
            "unexpected_content",
            "invalid_length",
            "too_large",
            "empty_response",
            "invalid_url",
        }
        else None,
        "rejected": sum(report["rejected"].values()),
        "counts": None
        if counts is None
        else {
            k: counts[k]
            for k in (
                "unique",
                "repeated",
                "published_24h",
                "published_since_check",
                "bodies",
                "characters",
                "title_candidates",
                "extra_clues",
            )
        },
        "cached_7d": stored,
        "cached_24h": recent,
    }
    folder = cache.path.parent / "checks"
    folder.mkdir(exist_ok=True)
    _write(folder / f"{key}.latest.json", receipt)
    # A 304, error or empty feed must not replace evidence of a usable receipt.
    if receipt["outcome"] == "verified":
        _write(folder / f"{key}.verified.json", receipt)
    return {"cached_7d": stored, "cached_24h": recent}
