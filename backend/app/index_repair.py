"""Inspect registered filing versions and repair missing or damaged rows, one writer at a time."""

import argparse
from collections import Counter
from contextlib import closing
from math import ceil

from .annual_setup import BATCH, DIM, MODEL, check_embedding_config, live_client, no_call
from .company_knowledge import load_version
from .db import LIVE, Database, stamp, time_of
from .filing_index import FilingIndex, IndexUnavailable
from .rngd import RngdError
from .sec_annual import HOME, Problem, record


def inspect(index, *, maintain=False):
    with index.db.transaction() as c:
        docs = c.execute(
            "SELECT company_id,doc_id,document_version FROM company_documents "
            "ORDER BY company_id,doc_id,document_version"
        ).fetchall()
    rows = []
    for company, doc, version in docs:
        row = {"company": company, "doc": doc, "version": version}
        rows.append(row)
        try:
            parts = load_version(index.db, version, company_id=company, document_id=doc)
        except (ValueError, LookupError, TypeError, OSError):
            row.update(state="source_or_receipt_error", issue="paragraphs")
            continue
        try:
            if maintain and index.recover_receipt(parts):
                row["receipt_restored"] = True
            verified, errors = index.inspect_parts(parts)
            if maintain and not errors:
                index.preserve_receipt(parts, verified)
        except (ValueError, LookupError, TypeError, OSError, IndexUnavailable):
            row.update(state="source_or_receipt_error", issue="checksums")
            continue
        row.update(
            total=len(parts),
            done=len(parts) - len(errors),
            errors=dict(Counter(errors.values())),
            max_calls=ceil(len(errors) / BATCH),
            state="pending" if errors else "ready",
        )
    return rows


def repair(index, embed_batch, *, budget, output=None):
    """A None embedder means plan only. A successful upsert is the durable checkpoint."""
    if type(budget) is not int or budget < 0:
        raise ValueError("Invalid budget")
    rows = inspect(index, maintain=embed_batch is not None)
    report = {
        "utc": stamp(),
        "rows": rows,
        "budget": budget,
        "max_calls": sum(r.get("max_calls", 0) for r in rows),
        "attempts": 0,
        "successful": 0,
        "inputs": 0,
        "status": "running",
    }

    def save():
        if output:
            record(output, report)

    def send(texts):
        if report["attempts"] >= budget:
            raise Problem("round_budget")
        report["attempts"] += 1
        vectors = embed_batch(texts)
        report["successful"] += 1
        report["inputs"] += len(texts)
        return vectors

    print(
        "Versions",
        len(rows),
        "remaining rows",
        sum(r["total"] - r["done"] for r in rows if "done" in r),
        "max requests",
        report["max_calls"],
        "budget",
        budget,
        flush=True,
    )
    save()
    if embed_batch is not None:
        for row in rows:
            if "done" not in row:
                continue

            def progress(n, item=row):
                item["done"] = n
                print(item["doc"], item["version"], n, "/", item["total"], flush=True)
                save()

            try:
                company, doc, version = row["company"], row["doc"], row["version"]
                row["written"] = index.index_version(
                    company,
                    doc,
                    version,
                    embed=no_call,
                    embed_batch=send,
                    batch_size=BATCH,
                    progress=progress,
                )
                _, errors = index.inspect_parts(
                    load_version(index.db, version, company_id=company, document_id=doc)
                )
                if errors:
                    raise IndexUnavailable("Incomplete repair")
                row["state"] = "ready"
            except (Problem, RngdError) as exc:
                report["stop"] = exc.code if isinstance(exc, RngdError) else str(exc)
                row["state"] = "paused"
                break
            except (ValueError, LookupError, TypeError, OSError, IndexUnavailable):
                row["state"] = "verification_failed"
            save()
    report["status"] = (
        "empty" if not rows else ("ready" if all(r["state"] == "ready" for r in rows) else "incomplete")
    )
    report["end"] = stamp()
    save()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--repair", action="store_true")
    parser.add_argument("--service", action="store_true")
    parser.add_argument("--budget", type=int, default=200)
    args = parser.parse_args()
    if not 0 <= args.budget <= 200:
        parser.error("Budget must be 0..200")
    try:
        check_embedding_config()
    except Problem as exc:
        print("Index configuration check failed:", str(exc))
        return 2
    home = LIVE.parent / "annual" if args.service else HOME
    dbfile = LIVE if args.service else home / "trial.sqlite3"
    if not dbfile.is_file():
        parser.error("Register filings with annual_setup first")
    output = home / ("repair-" + time_of().strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    client = None

    def send(texts):
        nonlocal client
        if client is None:
            client = live_client(service=True) if args.service else live_client()
        return client.embed_batch(texts)

    try:
        with closing(FilingIndex(Database(dbfile), model=MODEL, dimension=DIM)) as index:
            report = repair(index, None if args.plan else send, budget=args.budget, output=output)
    except ValueError as exc:
        if "Embedding configuration changed" not in str(exc):
            raise
        print("Model or dimension mismatch. Keep the current folder and use a separate index.")
        return 2
    print(output, report["status"], report.get("stop", ""), "successful batches", report["successful"])
    return int(report["status"] != "ready")


if __name__ == "__main__":
    raise SystemExit(main())
