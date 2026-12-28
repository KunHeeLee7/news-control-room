"""Checked SQLite copies for backups and restores. Never replace an existing database."""

import argparse
import os
import sqlite3
from contextlib import closing
from functools import cache
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

APP_ID = 1313034835
V1_SQL = Path(__file__).resolve().parents[1] / "migrations" / "001_init.sql"
V2_SQL = V1_SQL.with_name("002_companies.sql")
V3_SQL = V1_SQL.with_name("003_evidence_order.sql")
V4_SQL = V1_SQL.with_name("004_excluded.sql")
LATEST_VERSION = 4
V1_TABLES = (
    "sources",
    "articles",
    "events",
    "event_updates",
    "event_versions",
    "model_calls",
    "service_state",
)
V2_TABLES = V1_TABLES + ("companies", "company_documents", "event_companies", "match_evidence")
TABLES = {1: V1_TABLES, 2: V2_TABLES, 3: V2_TABLES, 4: V2_TABLES}


def migrations():
    return ((2, V2_SQL), (3, V3_SQL), (4, V4_SQL))


def _schema(conn):
    # Ignore SQLite's own objects and line endings from different Git checkouts.
    return {
        (kind, name): " ".join(sql.split())
        for kind, name, sql in conn.execute(
            "SELECT type, name, sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' "
            "AND (type IN ('table', 'view', 'trigger') OR name='ix_match_evidence_rank')"
        )
    }


@cache
def _expected_schema(version):
    with closing(sqlite3.connect(":memory:")) as ref:
        ref.executescript(V1_SQL.read_text(encoding="utf-8"))
        for target, sql in migrations():
            if target <= version:
                ref.executescript(sql.read_text(encoding="utf-8"))
        expected = _schema(ref)
        if {name for kind, name in expected if kind == "table"} != set(TABLES[version]):
            raise ValueError(f"Incomplete v{version} schema")
        return expected


def validate(conn, *, demo):
    """Accept only known schema versions and the requested service mode."""
    if conn.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        raise ValueError("Unrecognized database application ID")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version not in TABLES:
        raise ValueError(f"Unsupported database version: {version}")
    if _schema(conn) != _expected_schema(version):
        raise ValueError(f"Unexpected v{version} schema")
    state = conn.execute("SELECT mode FROM service_state WHERE id=1").fetchone()
    if state is None or state[0] != ("demo" if demo else "live"):
        raise ValueError("Demo/live database mismatch")
    return version


def check_integrity(conn):
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("SQLite integrity check failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("SQLite foreign key check failed")


def _verify_copy(src, dst, *, demo):
    version = validate(dst, demo=demo)
    if version != src.execute("PRAGMA user_version").fetchone()[0]:
        raise ValueError("Database version mismatch")
    check_integrity(dst)
    counts = {}
    for table in TABLES[version]:
        query = f"SELECT count(*) FROM {table}"
        counts[table] = src.execute(query).fetchone()[0]
        if counts[table] != dst.execute(query).fetchone()[0]:
            raise ValueError(f"Row count mismatch: {table}")
    for query in (
        "SELECT id, revision FROM events ORDER BY id",
        "SELECT event_id, revision FROM event_versions ORDER BY event_id, revision",
    ):
        if any(x != y for x, y in zip_longest(src.execute(query), dst.execute(query))):
            raise ValueError("Event ID or revision mismatch")
    return counts


def _check_destination(target):
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = target.with_name(target.name + suffix)
        if path.exists() or path.is_symlink():
            raise FileExistsError(path)


def copy_verified(source, destination, *, demo=False):
    """Copy one committed snapshot, including WAL, to a previously unused path."""
    source = Path(source).resolve(strict=True)
    target = Path(destination).absolute()
    if not source.is_file():
        raise ValueError("Source must be a database file")
    _check_destination(target)
    # Do not call Database(source): a missing input must never initialize a new DB.
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        src.execute("BEGIN")
        validate(src, demo=demo)
        with TemporaryDirectory(dir=target.parent, prefix=".ncr-copy-") as work:
            tmp = Path(work) / "snapshot.sqlite3"
            with closing(sqlite3.connect(tmp)) as dst:
                src.backup(dst)
                counts = _verify_copy(src, dst, demo=demo)
            # Publish only after closing SQLite. Both operations fail if a competing
            # process has created the destination since the initial check.
            _check_destination(target)
            if os.name == "nt":
                tmp.rename(target)
            else:
                os.link(tmp, target)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, help="New file in an existing directory")
    parser.add_argument("--demo", action="store_true", help="Require a demo database")
    args = parser.parse_args()
    try:
        counts = copy_verified(args.source, args.destination, demo=args.demo)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"{args.operation} failed: {exc}\n")
    print(args.operation, "verified", "demo" if args.demo else "live", counts)


if __name__ == "__main__":
    main()
