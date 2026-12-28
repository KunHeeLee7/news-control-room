"""Local disk policy. Only disposable, dated diagnostic logs can expire."""

import re
import shutil
import sqlite3
import warnings
from datetime import date, timedelta
from pathlib import Path

WARN = 2 * 1024**3
STOP = 512 * 1024**2


class UsageBlocked(sqlite3.OperationalError):
    pass


class StorageFull(sqlite3.OperationalError):
    pass


def check_space(folder, *, required=0):
    free = shutil.disk_usage(folder).free
    if free < STOP + required:
        raise StorageFull("storage_stop: free space below reserve")
    if free < WARN + required:
        warnings.warn("storage_warning: low disk space", RuntimeWarning, stacklevel=2)
    return free


def usage_hold(db_path):
    return Path(str(db_path) + ".filings") / "usage.hold"


def check_usage(db_path):
    if db_path.name == "news.sqlite3" and (db_path.parent / "snapshot.json").is_file():
        raise UsageBlocked("backup_is_not_a_service")
    try:
        usage_hold(db_path).lstat()
    except FileNotFoundError:
        return
    except OSError:
        pass
    raise UsageBlocked("restored_usage_unconfirmed")


def expire_logs(home: Path, today: date, *, apply=False):
    folder = home / "diagnostics"
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("Expected local diagnostics folder")
    expired = []
    for p in sorted(folder.glob("worker-*.log")):
        match = re.fullmatch(r"worker-(\d{4}-\d{2}-\d{2})\.log", p.name)
        if not match or p.is_symlink() or not p.is_file():
            continue
        try:
            day = date.fromisoformat(match[1])
        except ValueError:
            continue
        cutoff = today - timedelta(days=30)
        if day < cutoff and date.fromtimestamp(p.stat().st_mtime) < cutoff:
            expired.append(p.name)
            if apply:
                p.unlink()
    return expired
