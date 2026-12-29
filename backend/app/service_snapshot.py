"""Cold backup and staged restore of a local service. Stop all writers first."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from . import snapshots
from .annual_setup import DIM, MODEL
from .company_knowledge import load_version
from .db import Database, stamp, time_of
from .filing_index import FilingIndex
from .match_store import read_verified_match
from .news_loop import exclusive
from .sec_annual import COMPANIES
from .storage_policy import check_space, check_usage, expire_logs, usage_hold
from .vectors import default_folder

DB = "news.sqlite3"
INDEX = "news.knowledge.chroma"
FILES = DB + ".filings"
SEC = "annual/sec"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def plain(path):
    require(not path.is_symlink() and not path.is_junction(), "Linked backup path")
    return path


def inventory(home, *, live=False):
    """Only service assets. Never enumerate the repo, credentials or other experiments."""
    names = {}
    plain(home / "annual")
    for prefix in (FILES, SEC, INDEX):
        src = home / prefix
        if live and prefix == INDEX:
            src = default_folder(home / DB).with_suffix(".knowledge.chroma")
        require(plain(src).is_dir(), f"Missing {prefix}")
        for folder, dirs, files in src.walk(on_error=raise_error):
            for name in dirs + files:
                plain(folder / name)
            for name in files:
                f = folder / name
                rel = f.relative_to(src)
                require(f.is_file() and not name.startswith("."), "Unexpected asset")
                if prefix == SEC:
                    if name == "progress.json":
                        continue
                    require(
                        name == "manifest.json" or re.fullmatch("[0-9a-f]{64}[.]htm", name),
                        "Unexpected SEC file",
                    )
                if prefix == FILES:
                    require(name.endswith((".json", ".htm")), "Unexpected filing file")
                if prefix == INDEX:
                    require(
                        name == "chroma.sqlite3" or name.endswith((".bin", ".pickle", ".json")),
                        "Close Chroma first",
                    )
                names[(Path(prefix) / rel).as_posix()] = f
    for suffix in ("corrections", "quarantine"):
        folder = plain(home / (DB + "." + suffix))
        if not folder.exists():
            continue
        for file in folder.iterdir():
            require(
                plain(file).is_file() and file.name == digest(file) + ".json", "Damaged news archive"
            )
            names[file.relative_to(home).as_posix()] = file
    return names


def raise_error(exc):
    raise exc


def hashes(paths):
    result = {name: digest(p) for name, p in paths.items()}
    # Prior filings can outlive the active manifest. Do not bless altered originals.
    for name, checksum in result.items():
        if name.startswith(SEC + "/") and name.endswith(".htm"):
            require(Path(name).stem == checksum, "SEC raw file changed")
    return result


def copy_assets(paths, target):
    for name, source in paths.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)


def check_raw(folder, key):
    require(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key), "Invalid SEC digest")
    require(digest(folder / (key + ".htm")) == key, "SEC raw file changed")


def verify(home):
    """Verify only a private staged copy. Opening Chroma can change its files."""
    db = Database(home / DB)
    sec = home / SEC
    catalog = json.loads((sec / "manifest.json").read_text(encoding="utf8"))["companies"]
    with db.transaction() as c:
        snapshots.check_integrity(c)
        docs = c.execute(
            "SELECT company_id,doc_id,document_version FROM company_documents ORDER BY 1,2,3"
        ).fetchall()
        versions = {tuple(row) for row in docs}
        require({r[0] for r in docs} == {x.lower() for x in COMPANIES}, "Expected all ten companies")
        cards = 0
        replaced = defaultdict(list)
        cache = {}
        for row in c.execute("""SELECT m.* FROM event_companies m JOIN events e ON m.event_id=e.id AND m.revision=e.revision
                              WHERE m.state='done' AND m.relation IN ('direct','indirect')"""):
            match = read_verified_match(db, c, row, documents=cache)
            if match.review_issue == "superseded_filing":
                replaced[row["company_id"]].append(
                    (match.primary.published_at, match.article.published_at)
                )
            cards += 1
    tracking = home / FILES / "tracking"
    tracked = 0
    preparing = set()
    settled = {}
    for key in COMPANIES:
        at = time_of()
        released = []
        info = catalog[key]
        require(
            info["status"] == "saved"
            and info["ticker"] == key
            and (key.lower(), key.lower() + "-" + info["number"], 1) in versions,
            "SEC baseline mismatch",
        )
        check_raw(sec, info["sha256"])
        record = tracking / (key + ".json")
        if record.exists():
            data = json.loads(record.read_text(encoding="utf8"))
            entries = data["entries"]
            require(
                data["baseline"] == info["number"]
                and data["baseline"] in entries
                and data["through"] == entries[data["last_id"]]["accepted"],
                "Tracking mismatch",
            )
            for entry in entries.values():
                if entry.get("raw_hash"):
                    check_raw(tracking, entry["raw_hash"])
                when = time_of(entry["accepted"])
                if entry["state"] == "pending":
                    released.append(when)
                    preparing.add(entry["url"])
                    at = min(at, when - timedelta(seconds=1))
                if entry["state"] == "ready":
                    released.append(when)
                    require(
                        (key.lower(), entry["doc_id"], entry["version"]) in versions,
                        "Missing tracked version",
                    )
            tracked += 1
        settled[key.lower()] = stamp(at)
        for cited, news in replaced[key.lower()]:
            # Only a filing released in between may replace the cited one. Anything else is damage.
            require(
                any(time_of(cited) < when <= time_of(news) for when in released),
                "Filing unavailable for company at event time",
            )
    total = 0
    seen = set()
    require((home / INDEX / "chroma.sqlite3").is_file(), "Missing vector store")
    with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index:
        for company, doc, version in docs:
            parts = load_version(db, version, company_id=company, document_id=doc)
            if parts[0].url in preparing:
                continue  # The worker completes this index later. Nothing uses the filing until then.
            require(index._receipt(parts[0]).is_file(), "Missing verified checksums")
            vectors, errors = index.inspect_parts(parts)
            require(not errors and len(vectors) == len(parts), "Incomplete index")
            total += len(parts)
            if company not in seen:
                # Nothing is found from the release of a filing until it is ready. Look just before.
                hits = index.search(
                    next(iter(vectors.values())).tolist(), company_id=company, event_at=settled[company]
                )
                require(hits and all(p.company_id == company for p in hits), "Search failure")
                seen.add(company)
    require(len(seen) == len(COMPANIES), "Search failure")
    return {
        "documents": len(docs),
        "paragraphs": total,
        "searches": len(seen),
        "matches": cards,
        "tracked": tracked,
    }


def destination(target):
    if os.path.lexists(target):
        raise FileExistsError(target)
    require(os.name != "nt" or str(target.resolve()).isascii(), "Use an ASCII staging path on Windows")


def needs_full_backup(home, conn, version):
    """Check both the catalog and files. Either may be missing from a damaged service."""
    if version >= 2 and conn.execute("SELECT 1 FROM company_documents LIMIT 1").fetchone():
        return True
    # Include both possible Windows locations. Only absence permits the SQLite-only path.
    paths = [
        home / FILES,
        plain(home / "annual") / "sec",
        home / INDEX,
        default_folder(home / DB).with_suffix(".knowledge.chroma"),
        home / (DB + ".corrections"),
        home / (DB + ".quarantine"),
    ]
    for path in paths:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def backup(home, target):
    destination(target)
    with exclusive(plain(home.resolve(strict=True) / DB)):
        return backup_locked(home, target)


def backup_locked(home, target):
    """Caller holds the worker lock, including any subsequent upgrade."""
    destination(target)
    home = home.resolve(strict=True)
    path = plain(home / DB)
    require(path.is_file(), "Missing database")
    check_usage(path)
    with Database(path).transaction(True), TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / "snapshot"
        staged.mkdir()
        src = inventory(home, live=True)
        size = sum(p.stat().st_size for p in src.values()) + path.stat().st_size
        check_space(
            target.parent,
            required=size + Path(str(path) + "-wal").stat().st_size
            if Path(str(path) + "-wal").exists()
            else size,
        )
        before = hashes(src)
        counts = snapshots.copy_verified(path, staged / DB)
        copy_assets(src, staged)
        require(
            before == hashes(inventory(staged)) == hashes(inventory(home, live=True)),
            "Files changed during backup",
        )
        checked = verify(staged)
        manifest = {
            "utc": stamp(),
            "counts": counts,
            "checked": checked,
            "files": hashes({DB: staged / DB, **inventory(staged)}),
        }
        receipt = staged / "snapshot.json"
        receipt.write_text(json.dumps(manifest, sort_keys=True), encoding="utf8")
        checksum = digest(receipt)
        publish(staged, target)
    return dict(sha256=checksum, **checked)


def publish(staged, target):
    destination(target)
    staged.rename(target)


def restore(home, target, checksum):
    destination(target)
    # Check against a separately retained receipt before opening the local index.
    require(digest(plain(home / "snapshot.json")) == checksum, "Receipt mismatch")
    manifest = json.loads((home / "snapshot.json").read_text(encoding="utf8"))
    source = {DB: plain(home / DB), **inventory(home)}
    require(set(source) == set(manifest["files"]), "Asset list mismatch")
    check_space(target.parent, required=sum(p.stat().st_size for p in source.values()))
    with TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / "restored"
        staged.mkdir()
        copy_assets(source, staged)
        require(hashes({DB: staged / DB, **inventory(staged)}) == manifest["files"], "Damaged backup")
        with closing(sqlite3.connect(staged / DB)) as c:
            version = snapshots.validate(c, demo=False)
            counts = {
                t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in snapshots.TABLES[version]
            }
            require(counts == manifest["counts"], "Unexpected counts")
        checked = verify(staged)
        require(checked == manifest["checked"], "Verification mismatch")
        usage_hold(staged / DB).write_text(checksum, encoding="ascii")
        publish(staged, target)
    return dict(usage="blocked", **checked)


def reconcile(home, ledger):
    """An operator supplies the confirmed final ledger from the same stopped service."""
    path = home / DB
    hold = usage_hold(path)
    require(plain(hold).is_file() and path.is_file(), "No pending usage review")
    ledger = ledger.resolve(strict=True)
    require(not ledger.samefile(path), "Expected current ledger")
    check_usage(ledger)
    require(not (ledger.parent / "snapshot.json").exists(), "Not a current ledger")
    with (
        exclusive(path),
        exclusive(ledger),
        Database(path).transaction(True) as dst,
        closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as src,
    ):
        src.execute("BEGIN")
        snapshots.validate(src, demo=False)
        snapshots.check_integrity(src)
        fields = "request_id,quota_scope,model,task,started_at"
        prior = {r[0]: tuple(r[1:]) for r in dst.execute(f"SELECT {fields} FROM model_calls")}
        require(prior, "Cannot establish ledger continuity")
        added = 0
        for rid, scope, model, task, at, ms, outcome, error in src.execute(
            f"SELECT {fields},elapsed_ms,outcome,error_code FROM model_calls"
        ):
            if rid in prior:
                require(prior.pop(rid) == (scope, model, task, at), "Ledger conflict")
                continue
            # Later articles may not exist here. Preserve billing without dangling evidence.
            dst.execute(
                f"INSERT INTO model_calls({fields},elapsed_ms,outcome,error_code) VALUES(?,?,?,?,?,?,?,?)",
                (rid, scope, model, task, at, ms, outcome, error),
            )
            added += 1
        require(not prior, "Ledger history gap")
    hold.unlink()
    return {"added": added, "usage": "checked"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_subparsers(required=True, dest="action")
    for action in ("backup", "restore", "reconcile", "logs"):
        cmd = modes.add_parser(action)
        cmd.add_argument("home", type=Path)
        if action in ("backup", "restore"):
            cmd.add_argument("target", type=Path)
        if action == "restore":
            cmd.add_argument("--sha256", required=True)
        if action == "reconcile":
            cmd.add_argument("--confirmed-current-ledger", type=Path, required=True)
        if action == "logs":
            cmd.add_argument("--apply", action="store_true")
    args = p.parse_args()
    if args.action == "logs":
        print(expire_logs(args.home, date.today(), apply=args.apply))
    elif args.action == "reconcile":
        print(reconcile(args.home, args.confirmed_current_ledger))
    elif args.action == "backup":
        print(backup(args.home, args.target))
    else:
        print(restore(args.home, args.target, args.sha256))


if __name__ == "__main__":
    main()
