"""Rebuildable publisher cache. No access to the briefing DB, chat, or vector index."""

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from .db import stamp, time_of
from .rss_edition import Report, edition
from .rss_parse import Headline
from .rss_poll import PollState
from .rss_rights import rights
from .rss_sources import SOURCES, Use, source_for

SCHEMA = """
CREATE TABLE IF NOT EXISTS polls(
 source TEXT PRIMARY KEY, checked TEXT, due TEXT, success TEXT, etag TEXT,
 failures INTEGER, error TEXT, partial INTEGER
);
CREATE TABLE IF NOT EXISTS items(
 id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, title TEXT, url TEXT,
 published TEXT, received TEXT, saved TEXT, updated TEXT, revision INTEGER DEFAULT 1,
 fresh INTEGER
);
CREATE INDEX IF NOT EXISTS recent ON items(source, published DESC);
CREATE TABLE IF NOT EXISTS aliases(
 source TEXT, kind TEXT, value TEXT, item INTEGER REFERENCES items ON DELETE CASCADE,
 PRIMARY KEY(source,kind,value)
);
CREATE TABLE IF NOT EXISTS translations(
 source TEXT, title TEXT, started TEXT, result TEXT, PRIMARY KEY(source,title)
);
"""


def optional(value):
    return stamp(value) if value else None


class Cache:
    def __init__(self, folder):
        self.path = Path(folder) / "headlines.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def transaction(self, *, write=True):
        with closing(sqlite3.connect(self.path, timeout=1)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c

    @staticmethod
    def _poll(c, key, checked, state, partial=False):
        c.execute(
            "INSERT OR REPLACE INTO polls VALUES(?,?,?,?,?,?,?,?)",
            (
                key,
                stamp(checked),
                optional(state.next_at),
                optional(state.last_success_at),
                state.etag,
                state.failures,
                state.error,
                partial,
            ),
        )

    @staticmethod
    def purge(c, now):
        cutoff = stamp(now - timedelta(days=7))
        c.execute("DELETE FROM items WHERE published<=?", (cutoff,))
        c.execute("DELETE FROM translations WHERE started<=?", (cutoff,))

    def reserve(self, key, start):
        """Persist cooldown before network I/O, never advance the successful cursor here."""
        with self.transaction() as c:
            self.purge(c, start)
            row = c.execute("SELECT * FROM polls WHERE source=?", (key,)).fetchone()
            previous = PollState()
            if row:
                previous = PollState(
                    time_of(row["due"]),
                    time_of(row["success"]) if row["success"] else None,
                    row["etag"],
                    row["failures"],
                    row["error"],
                )
                if previous.error == "http_403" or start < previous.next_at:
                    return None
            due = start + timedelta(minutes=SOURCES[key].interval_minutes)
            self._poll(
                c,
                key,
                start,
                PollState(
                    due, previous.last_success_at, previous.etag, previous.failures, "in_progress"
                ),
            )
            return previous

    def resume_after_review(self, key):
        """Explicit operator decision only. Do not shorten a pending cooldown."""
        with self.transaction() as c:
            return bool(
                c.execute(
                    "UPDATE polls SET error=NULL, failures=0 WHERE source=? AND error='http_403'", (key,)
                ).rowcount
            )

    def finish(self, key, previous, result, items, now):
        with self.transaction() as c:
            for item in items:
                if item.source_key != key or not rights(key, item, enabled=frozenset([key])).store_title:
                    raise ValueError("unapproved headline")
                published = time_of(item.published_at)
                if now - timedelta(days=7) < published <= now:
                    self._save(
                        c,
                        item,
                        previous.last_success_at is not None and published > previous.last_success_at,
                        now,
                    )
            state = result.state
            if not source_for(key, Use.STORE_TITLE, enabled=frozenset({key})):
                # Retain timing/status only; even opaque server tags can include article data.
                state = replace(state, etag=None)
            self._poll(c, key, now, state, bool(result.rejected))

    @staticmethod
    def _save(c, item, fresh, now):
        key = item.source_key
        url = item.url.rstrip("/")
        matches = c.execute(
            """SELECT DISTINCT i.* FROM items i JOIN aliases a ON a.item=i.id
                  WHERE a.source=? AND ((a.kind='id' AND a.value=?) OR (a.kind='url' AND a.value=?))""",
            (key, item.item_id, url),
        ).fetchall()
        if len(matches) > 1:
            raise ValueError("conflicting identifiers")
        if not matches:
            ident = c.execute(
                """INSERT INTO items(source,title,url,published,received,saved,updated,fresh)
                       VALUES(?,?,?,?,?,?,?,?)""",
                (
                    key,
                    item.title,
                    item.url,
                    item.published_at,
                    item.received_at,
                    stamp(now),
                    item.updated_at,
                    fresh,
                ),
            ).lastrowid
        else:
            old = matches[0]
            ident = old["id"]
            if old["updated"] and (item.updated_at or "") < old["updated"]:
                return
            if old["title"] != item.title or old["url"].rstrip("/") != url:
                c.execute(
                    """UPDATE items SET title=?,url=?,saved=?,updated=?,revision=revision+1
                             WHERE id=?""",
                    (item.title, item.url, stamp(now), item.updated_at, ident),
                )
            elif item.updated_at and old["updated"] != item.updated_at:
                c.execute("UPDATE items SET updated=? WHERE id=?", (item.updated_at, ident))
        c.executemany(
            "INSERT OR IGNORE INTO aliases VALUES(?,?,?,?)",
            [(key, "id", item.item_id, ident), (key, "url", url, ident)],
        )

    def _collect(self, enabled, now, *, translator=None, pages=None):
        states = []
        rows = {}
        cutoff = stamp(now - timedelta(days=1))
        with self.transaction(write=False) as c:
            for key in sorted(enabled):
                source = source_for(key, Use.FETCH, enabled=enabled)
                if not source:
                    continue
                stored = source.allows(Use.STORE_TITLE) and source.allows(Use.DISPLAY_TITLE)
                transient = pages is not None and source.allows(Use.ATTRIBUTED_FEED)
                if not stored and not transient:
                    continue
                poll = c.execute("SELECT * FROM polls WHERE source=?", (key,)).fetchone()
                status = "checking"
                if poll:
                    if poll["due"] < stamp(now - timedelta(minutes=1)):
                        status = "stale"
                    elif poll["error"] == "in_progress":
                        status = "checking"
                    elif poll["error"]:
                        status = "failed"
                    else:
                        status = "partial" if poll["partial"] else "ok"
                states.append(
                    {
                        "key": key,
                        "kind": source.kind,
                        "publisher": source.publisher,
                        "status": status,
                        "checked_at": poll["checked"] if poll else None,
                        "success_at": poll["success"] if poll else None,
                        "latest_published_at": c.execute(
                            "SELECT MAX(published) FROM items WHERE source=? AND published<=?",
                            (key, stamp(now)),
                        ).fetchone()[0],
                    }
                )
                if pages is not None:
                    states[-1]["next_at"] = poll["due"] if poll else None
                if transient:
                    page = pages.get(key)
                    if page is None and status in {"ok", "partial"}:
                        # A successful check in a different process cannot restore RAM-only headlines.
                        states[-1]["status"] = "waiting"
                    states[-1]["latest_published_at"] = (
                        max((r.item.published_at for r in page.reports), default=None) if page else None
                    )
                if source.kind != "news" or not stored:
                    continue
                for r in c.execute(
                    """SELECT i.*, t.result FROM items i LEFT JOIN translations t
                              ON t.source=i.source AND t.title=i.title
                              WHERE i.source=? AND i.published>? AND i.published<=?
                              ORDER BY i.published DESC,i.id DESC""",
                    (key, cutoff, stamp(now)),
                ):
                    item = as_headline(r)
                    if rights(key, item, enabled=enabled).display_title:
                        rows[Report(item, r["revision"])] = {
                            "id": r["id"],
                            "publisher": source.publisher,
                            "ai": source.mark_ai_authored,
                            "title": item.title,
                            "url": item.url,
                            "published_at": item.published_at,
                            "received_at": item.received_at,
                            "saved_at": r["saved"],
                            "revision": r["revision"],
                            "fresh": bool(r["fresh"]),
                            "translation": r["result"]
                            if translator and translator.allowed(r, enabled)
                            else None,
                        }
        return states, rows

    def home(self, enabled, now, pages):
        """One read transaction. Only the local HTML view can include the live feeds."""
        states, rows = self._collect(enabled, now, pages=pages)
        feeds = (r for key, page in pages.items() for r in page.reports if r.item.source_key == key)
        return edition(rows, feeds, enabled=enabled, now=now), states, rows

    def local_edition(self, enabled, now, feeds, times):
        _, rows = self._collect(enabled, now)
        cached = (
            replace(
                r,
                item=replace(
                    r.item,
                    publisher_time=times.get((r.item.source_key, r.item.url, r.item.published_at)),
                ),
            )
            for r in rows
        )
        return edition(cached, feeds, enabled=enabled, now=now)

    def snapshot(self, enabled, now, *, translator=None):
        states, rows = self._collect(enabled, now, translator=translator)
        public = edition(rows, (), enabled=enabled, now=now)
        return {
            "server_at": stamp(now),
            "total": len(public.events),
            "items": [rows[event[0]] for event in public.top],
            "sources": states,
        }


def as_headline(row):
    key = row["source"]
    return Headline(
        key,
        SOURCES[key].publisher,
        str(row["id"]),
        row["title"],
        row["url"],
        row["published"],
        row["updated"],
        row["received"],
    )
