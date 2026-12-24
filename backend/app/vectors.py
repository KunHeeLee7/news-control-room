"""Chroma storage for externally supplied vectors. Use one indexing worker."""

from pathlib import Path

from .db import time_of


class VectorStore:
    def __init__(self, db, folder=None):
        import chromadb
        from chromadb.config import Settings

        self.db = db
        path = Path(folder) if folder else db.path.with_suffix(".chroma")
        self.client = chromadb.PersistentClient(
            path=str(path), settings=Settings(anonymized_telemetry=False)
        )
        self.collection = self.client.get_or_create_collection(
            "chroma_chunks", embedding_function=None, configuration={"hnsw": {"space": "cosine"}}
        )

    def write(self, job, chunks, vectors):
        """Each text must correspond to exactly one vector, all from the same model."""
        key = f"{job['kind']}:{job['id']}"
        rev = job["revision"]
        ids = [f"{key}:{rev}:{n}" for n in range(len(chunks))]
        meta = {
            "kind": job["kind"],
            "event_id": job["event_id"],
            "revision": rev,
            "published_ts": int(time_of(job["published_at"]).timestamp()),
            "doc_key": key,
        }
        if job["kind"] == "article":
            meta["article_id"] = job["id"]
        try:
            if not chunks or len(chunks) != len(vectors) or any(not t.strip() for t in chunks):
                raise ValueError("Missing document or vector")
            self.collection.upsert(
                ids=ids,
                documents=chunks,
                embeddings=vectors,
                metadatas=[dict(meta, part=i) for i in range(len(ids))],
            )
            if not self.db.finish_index(job):
                self.collection.delete(ids=ids)
                return False
            old = self.collection.get(where={"doc_key": key}, include=["metadatas"])
            drop = [
                i for i, m in zip(old["ids"], old["metadatas"]) if i not in ids and m["revision"] <= rev
            ]
            if drop:
                self.collection.delete(ids=drop)
            return True
        except Exception:
            self.db.finish_index(job, ok=False)
            raise

    def search(self, vector, *, event_id=None, kind=None, since=None, until=None, limit=5):
        """Filter by [since,until). Exclude stale cards even if an earlier cleanup failed."""
        if not 1 <= limit <= 100:
            raise ValueError(limit)
        clauses = []
        if event_id is not None:
            clauses.append({"event_id": event_id})
        if kind:
            clauses.append({"kind": kind})
        if since is not None:
            clauses.append({"published_ts": {"$gte": int(time_of(since).timestamp())}})
        if until is not None:
            clauses.append({"published_ts": {"$lt": int(time_of(until).timestamp())}})
        where = {"$and": clauses} if len(clauses) > 1 else next(iter(clauses), None)
        size = self.collection.count()
        if not size:
            return []
        result = self.collection.query(
            query_embeddings=[vector],
            where=where,
            n_results=min(size, limit * 3),
            include=["metadatas", "documents", "distances"],
        )
        hits = []
        with self.db.transaction() as c:
            for meta, text, dist in zip(
                result["metadatas"][0], result["documents"][0], result["distances"][0]
            ):
                if meta["kind"] == "card":
                    valid = c.execute(
                        "SELECT 1 FROM events WHERE id=? AND revision=? AND index_state='done'",
                        (meta["event_id"], meta["revision"]),
                    ).fetchone()
                else:
                    valid = c.execute(
                        "SELECT 1 FROM articles WHERE id=? AND event_id=? AND index_state='done'",
                        (meta["article_id"], meta["event_id"]),
                    ).fetchone()
                if valid:
                    hits.append(dict(meta, document=text, distance=dist))
                    if len(hits) == limit:
                        break
        return hits
