"""Report rolling-day supply from local evidence. Does not request data or run models."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path


def stats(times, at):
    # Round neither boundary to midnight. Each bucket is (start, end].
    days = [0] * 30
    for t in times:
        age = (at - t).days
        if 0 <= age < 30:
            days[age] += 1
    return {
        f"{n}d": {
            "count": sum(days[:n]),
            "peak": max(days[:n]),
            "empty": days[:n].count(0),
        }
        for n in (1, 7, 30)
    }


def gdelt_daily(payload, end):
    """Count complete UTC days only. A missing day is not a zero."""
    if (
        payload["query_details"]["date_resolution"] != "day"
        or len(payload["timeline"]) != 1
    ):
        raise ValueError("Expected one daily series")
    series = payload["timeline"][0]
    if series["series"] != "Article Count":
        raise ValueError("Expected raw article counts")
    daily = {}
    for row in series["data"]:
        day = datetime.strptime(row["date"], "%Y%m%dT000000Z").date()
        value = row["value"]
        if day in daily or type(value) is not int or value < 0:
            raise ValueError("Invalid day or count")
        daily[day] = value
    result = {}
    for n in (1, 7, 30):
        window = [end - timedelta(days=i) for i in range(1, n + 1)]
        values = [daily[d] for d in window if d in daily]
        result[f"{n}d"] = {
            "observed": sum(values) if values else None,
            "peak": max(values, default=None),
            "missing": [str(d) for d in window if d not in daily],
        }
    return result


def report(folder, counts=None):
    feed = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    survey = json.loads(counts.read_text(encoding="utf-8")) if counts else None
    at = datetime.fromisoformat(feed["utc"])
    if survey:
        at = min(at, datetime.fromisoformat(survey["utc"]))
    at = at.astimezone(UTC)
    with closing(
        sqlite3.connect(
            (folder / "test.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        rows = db.execute("SELECT url,published_at FROM articles").fetchall()
        if (
            len(dict(rows)) != len(rows)
            or not rows
            or any(r["status"] != "ok" for r in feed["results"].values())
        ):
            raise ValueError("Incomplete or duplicate capture")
        base = [
            datetime.fromisoformat(t)
            for url, t in rows
            if not url.startswith("https://www.whitehouse.gov/fact-sheets/")
        ]
        all_times = [datetime.fromisoformat(t) for _, t in rows]
        for size in (1, 7, 30):
            sql = db.execute(
                """SELECT count(DISTINCT url) FROM articles
                WHERE published_at > ? AND published_at <= ?""",
                tuple(
                    v.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                    for v in (at - timedelta(days=size), at)
                ),
            ).fetchone()[0]
            if sql != stats(all_times, at)[f"{size}d"]["count"]:
                raise ValueError("SQL mismatch")
    combined = stats(all_times, at)
    result = {
        "utc": at.isoformat(),
        "base": stats(base, at),
        "combined": combined,
        "calls_if_14_each": {
            "avg_7d": combined["7d"]["count"] * 14 / 7,
            "peak_7d": combined["7d"]["peak"] * 14,
            "initial": len(rows) * 14,
        },
    }
    if not survey:
        return result
    offset = (datetime.fromisoformat(survey["utc"]) - at).total_seconds()
    result["survey_cutoff_gap_seconds"] = offset
    # The survey retains only 30 days from its own cutoff. Earlier cutoffs are lower bounds.
    seen = {}
    selected = {}
    for key, src in survey["sources"].items():
        if src["status"] != "ok":
            result[key] = src["status"]
            continue
        records = src["records"]
        if len({r["id"] for r in records}) != len(records):
            raise ValueError("Duplicate source ID")
        result[key] = stats([datetime.fromisoformat(r["time"]) for r in records], at)
        if key.endswith("-IR") or key == "BLS":
            continue
        for r in records:
            uid = r["id"]
            if seen.setdefault(uid, r) != r:
                raise ValueError("Conflicting accession")
            if r["form"] in {"8-K", "8-K/A", "10-Q", "10-Q/A", "10-K", "10-K/A"}:
                selected[uid] = r
    for label, group in [("SEC_covered", seen), ("SEC_selected", selected)]:
        if seen:
            result[label] = stats(
                [datetime.fromisoformat(r["time"]) for r in group.values()], at
            )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--counts", type=Path)
    parser.add_argument(
        "--gdelt",
        type=Path,
        help="Optional saved GDELT TimelineVolRaw daily JSON ending on the UTC capture date",
    )
    args = parser.parse_args()
    output = report(args.folder, args.counts)
    if args.gdelt:
        output["GDELT_UTC_days"] = gdelt_daily(
            json.loads(args.gdelt.read_text(encoding="utf-8")),
            datetime.fromisoformat(output["utc"]).date(),
        )
    print(json.dumps(output, indent=2))
