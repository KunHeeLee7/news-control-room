"""Read-only event comparison. Never send these decisions to apply_result."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
from itertools import batched
from uuid import uuid4

from .classify import judge_candidates
from .db import Database, stamp, time_of

LIMIT = 5


@dataclass(frozen=True)
class Prediction:
    candidates: tuple[tuple[str, int], ...]
    relation: str
    target: tuple[str, int] | None


def _history(db, at, article_id):
    """Use the last knowable version, never today's event or attached headlines."""
    with db.transaction() as c:
        rows = c.execute(
            """WITH visible AS (
                SELECT v.event_id, v.revision, v.snapshot_json, a.title, a.published_at,
                       row_number() OVER (
                           PARTITION BY v.event_id ORDER BY v.revision DESC
                       ) AS rank
                FROM event_versions v JOIN articles a ON v.article_id=a.id
                WHERE v.changed_at < :at AND a.published_at < :at AND a.collected_at < :at
                  AND NOT EXISTS (
                      SELECT 1 FROM event_versions self
                      WHERE self.article_id=:aid AND self.event_id=v.event_id
                        AND self.revision<=v.revision
                  )
            )
            SELECT * FROM visible WHERE rank=1 ORDER BY event_id""",
            {"at": at, "aid": article_id},
        ).fetchall()
    cards = {}
    for row in rows:
        card = json.loads(row["snapshot_json"])
        if (
            card["id"] != row["event_id"]
            or card["revision"] != row["revision"]
            or card["published_at"] != row["published_at"]
        ):
            raise ValueError("Inconsistent historical card")
        card.update(event_id=row["event_id"], headline=row["title"])
        cards[row["event_id"]] = card
    return cards


def _sqlite(cards, article, label, at):
    # Reuse the production title/topic ranking against only historical fields.
    with closing(sqlite3.connect(":memory:")) as c:
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE events (
            id TEXT PRIMARY KEY, revision INTEGER, title_ko TEXT, summary_ko TEXT,
            published_at TEXT, country TEXT, institution TEXT, indicator TEXT,
            period_key TEXT, release_stage TEXT, headline TEXT)""")
        c.executemany(
            """INSERT INTO events VALUES (
                :event_id, :revision, :title_ko, :summary_ko, :published_at, :country,
                :institution, :indicator, :period_key, :release_stage, :headline)""",
            cards.values(),
        )
        c.execute("""CREATE VIEW articles AS
            SELECT id AS event_id, headline AS title, title_ko, published_at, 'done' AS state
            FROM events""")
        ranked = Database._rank_candidates(
            c,
            article["title"],
            at,
            country=article.get("country"),
            institution=article.get("institution"),
            indicator=label.indicator,
            period_key=label.period_key,
        )
    return [cards[r["event_id"]] for r in ranked[:LIMIT]]


def _vector(cards, article, at, client):
    """Rebuild the legacy 60-day card baseline without touching either live index."""
    since = stamp(time_of(at) - timedelta(days=60))
    recent = [card for card in cards.values() if card["published_at"] >= since]
    if not recent:
        return []

    import chromadb
    from chromadb.config import Settings

    store = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    name = f"replay-{uuid4().hex}"
    index = store.create_collection(
        name, embedding_function=None, configuration={"hnsw": {"space": "cosine"}}
    )
    try:
        for group in batched(recent, 16):
            texts = [card["title_ko"] + "\n" + card["summary_ko"] for card in group]
            index.add(
                ids=[card["event_id"] for card in group],
                embeddings=client.embed_batch(texts),
            )
        result = index.query(
            query_embeddings=[client.embed(article["title"])],
            n_results=min(len(recent), LIMIT),
            include=[],
        )
        return [cards[key] for key in result["ids"][0]]
    finally:
        store.delete_collection(name)


def _predict(client, article, candidates):
    found, relation = judge_candidates(client, article, candidates)
    return Prediction(
        tuple((card["event_id"], card["revision"]) for card in candidates),
        relation,
        (found["event_id"], found["revision"]) if found else None,
    )


def compare_event(db, client, article, label):
    """Evaluate one labeled article at its publication instant. No automatic match."""
    aid = article.get("article_id")
    if not label.is_event or not article.get("published_at") or type(aid) is not int or aid < 1:
        raise ValueError("Expected a dated event article with an ID")
    at = stamp(article["published_at"])
    cards = _history(db, at, aid)
    sql = _sqlite(cards, article, label, at)
    vector = _vector(cards, article, at, client)
    return {
        "sqlite": _predict(client, article, sql),
        "vector": _predict(client, article, vector),
    }
