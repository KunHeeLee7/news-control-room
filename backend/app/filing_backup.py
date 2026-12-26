"""Copy a committed SQLite snapshot together with its registered filing versions."""

import argparse
import os
import shutil
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from . import company_knowledge as filings
from .db import Database
from .snapshots import copy_verified


def _copy_versions(source: Path, db: Database) -> None:
    # Enumerate the frozen copy, never a later view of the original database.
    folder = source.with_name(source.name + ".filings")
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("Expected a local filing folder")
    with db.transaction() as c:
        rows = c.execute(
            "SELECT company_id, doc_id, document_version, content_hash FROM company_documents"
        )
        for company, doc, version, digest in rows:
            # The same content may belong to multiple versions. Validate each registration.
            if not isinstance(digest, str) or not digest:
                raise ValueError("Invalid filing hash")
            target = filings._snapshot(db, digest)
            if not target.exists():
                original = folder / target.name
                if original.is_symlink() or not original.is_file():
                    raise ValueError("Missing or invalid filing file")
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(original, target)
            try:
                parts = filings.read_version(db, c, version, company_id=company, document_id=doc)
                filings._encode(tuple((part.section, part.text) for part in parts))
            except (ValueError, TypeError, LookupError) as exc:
                raise ValueError(f"Invalid filing snapshot at version {version}") from exc


def _check_demo(db: Database, event: str, ticker: str) -> None:
    """Run both HTTP paths in process. No live generator or vector store is attached."""
    from fastapi.testclient import TestClient

    from .main import create_app

    ticker = ticker.strip().upper()
    with TestClient(create_app(db)) as client:
        feed = client.get("/briefings", params={"tickers": ticker})
        reply = client.post(
            "/ask", json={"event_id": event, "ticker": ticker, "question": "왜 관련이 있어?"}
        )
    if feed.status_code == reply.status_code == 200:
        answer = reply.json()
        for card in feed.json()["items"]:
            if card["event_id"] != event or card["revision"] != answer.get("revision"):
                continue
            for match in card["matches"]:
                if (
                    match["ticker"] == answer.get("ticker") == ticker
                    and answer.get("event_id") == event
                    and answer.get("answer_status") == "answered"
                    and len(match["evidence"]) == 2
                    and match["evidence"] == answer.get("evidence")
                ):
                    return
    raise ValueError("Demo card and answer did not confirm the same two sources")


def copy_bundle(
    source: Path,
    destination: Path,
    *,
    restore: bool = False,
    demo: bool = False,
    check: tuple[str, str] | None = None,
) -> Path:
    """Publish DB and filings together in a new directory. Never switch the running app."""
    if check is not None and not demo:
        raise ValueError("Evidence rehearsal requires --demo")
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    name = "restored.sqlite3" if restore else "backup.sqlite3"
    with TemporaryDirectory(dir=destination.parent, prefix=".ncr-filings-") as work:
        staged = Path(work) / "bundle"
        staged.mkdir()
        path = staged / name
        counts = copy_verified(source, path, demo=demo)
        if "company_documents" not in counts:
            raise ValueError("Use app.snapshots for v1 databases")
        db = Database(path, demo=demo)
        _copy_versions(source, db)
        if check is not None:
            _check_demo(db, *check)
        # No partial DB at the destination on a missing file or failed API check.
        if os.path.lexists(destination):
            raise FileExistsError(destination)
        staged.rename(destination)
    return destination / name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore"))
    parser.add_argument("source", type=Path, help="Existing SQLite file with adjacent .filings")
    parser.add_argument("destination", type=Path, help="New directory under an existing parent")
    parser.add_argument("--demo", action="store_true", help="Require a demo database")
    parser.add_argument("--check", nargs=2, metavar=("EVENT_ID", "TICKER"), help="Verify demo evidence")
    args = parser.parse_args()
    try:
        path = copy_bundle(
            args.source,
            args.destination,
            restore=args.operation == "restore",
            demo=args.demo,
            check=tuple(args.check) if args.check else None,
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"{args.operation} failed: {exc}\n")
    print(args.operation, "files verified", path, "evidence=2" if args.check else "evidence=not_checked")


if __name__ == "__main__":
    main()
