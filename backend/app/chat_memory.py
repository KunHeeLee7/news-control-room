"""Remembers which answers this server gave, so a restart does not end every conversation.

Only keyed digests are kept, never a question or an answer. The screen sends the text back.
"""

import hashlib
import json
import logging
import secrets
import sqlite3
from collections import OrderedDict
from contextlib import closing
from pathlib import Path
from threading import Lock

KEPT = 20_000
RECENT = 1024
log = logging.getLogger(__name__)


def digest(value, key=b""):
    return hashlib.blake2b(json.dumps(value).encode(), key=key, digest_size=32).hexdigest()


class ChatMemory:
    """A small file next to the news database. Without it, answers are remembered until restart."""

    def __init__(self, path: Path):
        self.path = path
        self._recent = OrderedDict()
        self._lock = Lock()
        self._secret = secrets.token_bytes(32)
        try:
            with closing(self._open()) as c, c:
                c.execute("CREATE TABLE IF NOT EXISTS secret(id INTEGER PRIMARY KEY, value BLOB)")
                c.execute(
                    "CREATE TABLE IF NOT EXISTS answers"
                    "(id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, cards TEXT NOT NULL,"
                    " aside INTEGER NOT NULL)"
                )
                c.execute("INSERT OR IGNORE INTO secret VALUES(1,?)", (self._secret,))
                self._secret = c.execute("SELECT value FROM secret WHERE id=1").fetchone()[0]
        except (sqlite3.Error, OSError) as exc:
            log.warning("chat memory file unavailable: %s", type(exc).__name__)

    def _open(self):
        return sqlite3.connect(self.path, timeout=2)

    def add(self, turn, cards, aside=False):
        """Cards are the news the answer cited. An aside was not about the collected sources."""
        key, cards = digest(turn, self._secret), [digest(card) for card in cards]
        with self._lock:
            self._recent[key] = frozenset(cards), aside
            self._recent.move_to_end(key)
            if len(self._recent) > RECENT:
                self._recent.popitem(last=False)
        try:
            with closing(self._open()) as c, c:
                row = c.execute(
                    "INSERT OR REPLACE INTO answers(key,cards,aside) VALUES(?,?,?)",
                    (key, json.dumps(cards), aside),
                ).lastrowid
                c.execute("DELETE FROM answers WHERE id<=?", (row - KEPT,))
        except (sqlite3.Error, OSError) as exc:
            log.warning("chat memory not saved: %s", type(exc).__name__)

    def _find(self, turn):
        key = digest(turn, self._secret)
        with self._lock:
            found = self._recent.get(key)
        if found:
            return found
        try:
            with closing(self._open()) as c:
                row = c.execute("SELECT cards,aside FROM answers WHERE key=?", (key,)).fetchone()
        except (sqlite3.Error, OSError):
            return None
        return (frozenset(json.loads(row[0])), bool(row[1])) if row else None

    def holds(self, turn, cards=None):
        """Whether this server gave the answer and the news it cited is still among the cards."""
        found = self._find(turn)
        if found is None:
            return False
        return cards is None or found[0] <= {digest(card) for card in cards}

    def aside(self, turn):
        found = self._find(turn)
        return bool(found and found[1])
