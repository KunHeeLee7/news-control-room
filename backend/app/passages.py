"""Question-time retrieval for /ask: passages of one official article and one company's filings."""

import logging
import math
import re
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from functools import cache
from threading import Lock

from .company_knowledge import Paragraph, versions_at
from .db import Database, time_of
from .filing_index import FilingIndex
from .rngd import RngdError

SIZE = 900  # Characters per passage. Long enough to keep a claim with its subject.
NEWS_LIMIT = 6
FILING_LIMIT = 5
READ_LIMIT = 2  # Articles read in full for a question about the company itself.
CARD_VECTORS = 4096
# The embedding model expects an instruction on the query side only.
QUERY = "Instruct: Given a question, retrieve the passages that answer it\nQuery: "
# Without naming the document type, short brand sentences outrank the risk paragraphs.
FILING_QUERY = (
    "Instruct: Given a question about a company, retrieve the annual report paragraphs that answer it\n"
    "Query: "
)
log = logging.getLogger(__name__)


class _NoRoom(Exception):
    pass


@dataclass(frozen=True)
class Found:
    news: tuple[str, ...] = ()
    filings: tuple[Paragraph, ...] = ()


@dataclass(frozen=True)
class Card:
    """One verified news item of a company, before its article is read."""

    event_id: str
    article_id: int
    text: str


@dataclass(frozen=True)
class FirmFound:
    order: tuple[str, ...] = ()  # Event IDs, the closest to the question first.
    news: dict[str, tuple[str, ...]] = field(default_factory=dict)
    filings: tuple[Paragraph, ...] = ()


def split(body: str) -> list[str]:
    """Pack whole paragraphs. Cut inside one only when it is longer than a passage."""
    pieces = []
    for block in re.split(r"\n\s*\n", body):
        block = " ".join(block.split())
        while len(block) > SIZE:
            ends = [m.end() for m in re.finditer(r"[.!?;]\s", block[:SIZE])]
            cut = ends[-1] if ends else block.rfind(" ", 1, SIZE)
            cut = cut if cut > 0 else SIZE
            pieces.append(block[:cut].strip())
            block = block[cut:].strip()
        if block:
            pieces.append(block)
    result = []
    for piece in pieces:
        if result and len(result[-1]) + len(piece) + 1 <= SIZE:
            result[-1] += "\n" + piece
        else:
            result.append(piece)
    return result


@dataclass
class Retriever:
    """Called once per question. An index problem falls back to the card, a model error does not."""

    embed: Callable[[str], Sequence[float]]
    embed_batch: Callable[[list[str]], Sequence[Sequence[float]]]
    model: str
    dimension: int
    room: Callable[[], int] | None = None  # Calls left for questions. None means no limit.
    _store: object = field(default=None, repr=False)
    _ready: dict = field(default_factory=dict, repr=False)
    _cards: dict = field(default_factory=dict, repr=False)  # Card text to its vector.
    # Held only for local Chroma access, never while waiting for the model.
    _lock: Lock = field(default_factory=Lock, repr=False)

    def __call__(
        self, db: Database, query: str, *, article_id: int, company_id=None, event_at=None
    ) -> Found:
        ask = (FILING_QUERY if company_id else QUERY) + query
        vector = cache(lambda: self._spend(1) and self.embed(ask))
        return Found(
            self._safe(self._news, db, vector, article_id),
            self._safe(self._filings, db, vector, company_id, event_at) if company_id else (),
        )

    def firm(self, db: Database, query: str, cards: Sequence[Card], *, company_id=None, at) -> FirmFound:
        """Rank news, read the closest articles and, for one company, search its filings."""
        both = cache(lambda: self._spend(1) and self.embed_batch([QUERY + query, FILING_QUERY + query]))

        def vector():
            return both()[0]

        def filing():
            return both()[1]

        order = self._safe(self._rank, vector, cards) or tuple(cards)
        return FirmFound(
            tuple(card.event_id for card in order),
            {c.event_id: self._safe(self._news, db, vector, c.article_id) for c in order[:READ_LIMIT]},
            self._safe(self._filings, db, filing, company_id, at) if company_id else (),
        )

    def _rank(self, vector, cards):
        if len(cards) < 2:
            return tuple(cards)
        missing = [t for t in dict.fromkeys(card.text for card in cards) if t not in self._cards]
        self._spend((len(missing) + 31) // 32 + 1)
        for i in range(0, len(missing), 32):
            batch = missing[i : i + 32]
            self._cards.update(zip(batch, self.embed_batch(batch), strict=True))
        query = vector()

        def closeness(card):
            other = self._cards[card.text]
            size = math.hypot(*query) * math.hypot(*other)
            return sum(a * b for a, b in zip(query, other, strict=True)) / size if size else 0.0

        ranked = tuple(sorted(cards, key=closeness, reverse=True))
        while len(self._cards) > CARD_VECTORS:
            self._cards.pop(next(iter(self._cards)), None)
        return ranked

    def _spend(self, calls):
        """Keep one call for the answer itself. Searching without answering helps nobody."""
        if self.room is not None and self.room() <= calls:
            raise _NoRoom
        return True

    @staticmethod
    def _safe(search, *args):
        try:
            return search(*args)
        except RngdError:
            raise
        except _NoRoom:
            return ()  # Keep what the other search already found.
        except Exception as exc:  # noqa: BLE001 - Chroma raises many unrelated types.
            # Never log the question.
            log.warning("%s unavailable: %s", search.__name__, type(exc).__name__)
            return ()

    def _news(self, db, vector, article_id):
        with db.transaction() as c:
            row = c.execute(
                "SELECT id,event_id,published_at,title,body_text FROM articles WHERE id=? AND state='done'",
                (article_id,),
            ).fetchone()
        parts = split(row["body_text"] or "") if row else []
        if len(parts) <= NEWS_LIMIT:
            return tuple(parts)  # The whole article fits, so there is nothing to select.
        key = f"article:{article_id}"
        with self._lock:
            indexed = self._indexed(db, key, parts)
        vectors = None if indexed else self._embed_parts(article_id, row["title"], parts)
        query = list(vector())
        # Chroma allows one writer. Only the server process uses this folder.
        with self._lock:
            if vectors and not self._indexed(db, key, parts):
                job = {k: row[k] for k in ("id", "event_id", "published_at")}
                self._store.write(job | {"kind": "article", "revision": 1}, parts, vectors)
            hits = self._store.collection.query(
                query_embeddings=[query],
                where={"doc_key": key},
                n_results=NEWS_LIMIT,
                include=["documents"],
            )["documents"][0]
        self._ready.pop(article_id, None)
        # SQLite is the source of truth. Reading order keeps "it" and "they" close to their subject.
        return tuple(part for part in parts if part in hits)

    def _indexed(self, db, key, parts):
        from .vectors import VectorStore

        if self._store is None or self._store.db is not db:
            self._store = VectorStore(db)
        stored = self._store.collection.get(where={"doc_key": key}, include=["documents"])
        return sorted(stored["documents"]) == sorted(parts)

    def _embed_parts(self, article_id, title, parts):
        """Keep finished batches in memory, so a later failure does not pay for them again."""
        done = self._ready.setdefault(article_id, {})
        missing = [part for part in dict.fromkeys(parts) if part not in done]
        self._spend((len(missing) + 31) // 32 + 1)
        for i in range(0, len(missing), 32):
            batch = missing[i : i + 32]
            done.update(zip(batch, self.embed_batch([f"{title}\n{p}" for p in batch]), strict=True))
        return [done[part] for part in parts]

    def _filings(self, db, vector, company_id, event_at):
        with db.transaction() as c:
            if not versions_at(c, company_id, time_of(event_at)):
                return ()
        query = vector()
        with self._lock, closing(FilingIndex(db, model=self.model, dimension=self.dimension)) as index:
            return tuple(
                index.search(query, company_id=company_id, event_at=event_at, limit=FILING_LIMIT)
            )
