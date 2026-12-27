"""Search only registered filing paragraphs. No model calls or news writes during search."""

import hashlib
import json
import math
import os
from collections.abc import Callable, Sequence
from dataclasses import asdict
from itertools import batched
from pathlib import Path

from .company_knowledge import Paragraph, load_version, versions_at
from .db import Database, time_of
from .vectors import default_folder


class IndexUnavailable(RuntimeError):
    """Eligible evidence exists, but the index cannot safely serve it."""


def _id(part: Paragraph) -> str:
    key = [part.company_id, part.document_id, part.document_version, part.part_id]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def _metadata(part: Paragraph) -> dict:
    fields = asdict(part)
    fields.pop("text")
    return fields


class FilingIndex:
    """One writer per folder. The caller supplies vectors from a single declared model."""

    def __init__(self, db: Database, *, model: str, dimension: int, folder: Path | None = None):
        import chromadb
        from chromadb.config import Settings

        if (
            not isinstance(model, str)
            or not model.strip()
            or type(dimension) is not int
            or dimension < 1
        ):
            raise ValueError("Invalid embedding configuration")
        self.db = db
        self.dimension = dimension
        self.path = (
            Path(folder).resolve()
            if folder
            else default_folder(db.path).with_suffix(".knowledge.chroma")
        )
        if os.name == "nt" and not str(self.path).isascii():
            raise ValueError("Chroma folder must be an ASCII path on Windows")
        self.path.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(
            path=str(self.path), settings=Settings(anonymized_telemetry=False)
        )
        config = {"model": model, "dimension": dimension, "format": 1}
        try:
            self.collection = self.client.get_or_create_collection(
                "company_knowledge",
                embedding_function=None,
                configuration={"hnsw": {"space": "cosine", "ef_search": 512, "ef_construction": 256}},
                metadata=config,
            )
            graph = self.collection.configuration_json.get("hnsw") or {}
            if (
                self.collection.metadata != config
                or graph.get("space") != "cosine"
                or graph.get("ef_search", 0) < 512
            ):
                raise ValueError("Embedding configuration changed. Use a separate index folder.")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self.client.close()

    def _vector(self, vector: Sequence[float]) -> list[float]:
        if len(vector) != self.dimension or any(type(x) not in (float, int) for x in vector):
            raise ValueError("Invalid embedding size or type")
        try:
            norm = math.hypot(*vector)
        except OverflowError:
            raise ValueError("Invalid embedding magnitude") from None
        if not math.isfinite(norm) or not norm:
            raise ValueError("Expected a finite nonzero vector")
        return [x / norm for x in vector]

    def index_version(
        self,
        company_id: str,
        document_id: str,
        version: int,
        *,
        embed: Callable[[str], Sequence[float]],
        embed_batch: Callable[[list[str]], Sequence[Sequence[float]]] | None = None,
        batch_size: int = 32,
        reuse_from: tuple[str, int] | None = None,
    ) -> int:
        """Write one complete registered version. Return the number of rows written."""
        if type(batch_size) is not int or not 1 <= batch_size <= 32:
            raise ValueError("Expected batch size 1..32")
        parts = load_version(self.db, version, company_id=company_id, document_id=document_id)
        ids = [_id(p) for p in parts]
        present = self.collection.get(ids=ids, include=["documents", "metadatas"])
        existing = {
            key: (text, meta)
            for key, text, meta in zip(
                present["ids"], present["documents"], present["metadatas"], strict=True
            )
        }
        pending = [
            (key, p)
            for key, p in zip(ids, parts, strict=True)
            if existing.get(key) != (p.text, _metadata(p))
        ]
        if not pending:
            return 0

        # Unchanged text can reuse a vector, but citations still need the new version and URL.
        cache = {}
        prior = (document_id, version - 1) if version > 1 else reuse_from
        if prior:
            old_parts = load_version(self.db, prior[1], company_id=company_id, document_id=prior[0])
            trusted = {_id(p): p for p in old_parts}
            previous = self.collection.get(
                ids=list(trusted), include=["documents", "metadatas", "embeddings"]
            )
            for key, text, meta, vector in zip(
                previous["ids"],
                previous["documents"],
                previous["metadatas"],
                previous["embeddings"],
                strict=True,
            ):
                if text == trusted[key].text and meta == _metadata(trusted[key]):
                    cache[text] = self._vector(vector.tolist())
        # On resume a repeated paragraph may already be in a completed batch of this revision.
        done = [
            key for key, p in zip(ids, parts, strict=True) if existing.get(key) == (p.text, _metadata(p))
        ]
        if done:
            partial = self.collection.get(ids=done, include=["documents", "embeddings"])
            for text, vector in zip(partial["documents"], partial["embeddings"], strict=True):
                cache[text] = self._vector(vector.tolist())
        # Keep completed batches if the provider stops mid-filing. Search requires every ID.
        for batch in batched(pending, batch_size):
            missing = list(dict.fromkeys(p.text for _, p in batch if p.text not in cache))
            if missing:
                new = embed_batch(missing) if embed_batch else [embed(text) for text in missing]
                for text, vector in zip(missing, new, strict=True):
                    cache[text] = self._vector(vector)
            vectors = [cache[p.text] for _, p in batch]
            self.collection.upsert(
                ids=[key for key, _ in batch],
                documents=[p.text for _, p in batch],
                metadatas=[_metadata(p) for _, p in batch],
                embeddings=vectors,
            )
        return len(pending)

    def _versions(self, company_id, at):
        with self.db.transaction() as c:
            return versions_at(c, company_id, at)

    def search(
        self, vector: Sequence[float], *, company_id: str, event_at: str, limit: int = 5
    ) -> list[Paragraph]:
        """Return API B candidates, never a relevance verdict. A missing index is not a negative match."""
        if (
            not isinstance(company_id, str)
            or not company_id.strip()
            or not isinstance(event_at, str)
            or not event_at
            or type(limit) is not int
            or not 1 <= limit <= 100
        ):
            raise ValueError("Expected a company, event time and limit 1..100")
        at = time_of(event_at)
        query = self._vector(vector)
        versions = self._versions(company_id, at)
        if not versions:
            return []

        # For the demo corpus, build the allow-list from the verified SQLite-backed snapshots.
        # Earlier revisions remain available for replay, never as a fallback for a missing correction.
        eligible = {}
        try:
            for doc_id, row in versions.items():
                for p in load_version(
                    self.db, row["document_version"], company_id=company_id, document_id=doc_id
                ):
                    eligible[_id(p)] = p
        except (OSError, ValueError, LookupError) as exc:
            raise IndexUnavailable("Cannot verify filing snapshot") from exc
        ids = list(eligible)
        if set(self.collection.get(ids=ids, include=[])["ids"]) != set(ids):
            raise IndexUnavailable("Missing filing paragraphs")
        result = self.collection.query(
            query_embeddings=[query],
            ids=ids,
            where={"company_id": company_id},
            n_results=min(limit, len(ids)),
            include=["documents", "metadatas"],
        )
        hits = []
        for key, text, meta in zip(
            result["ids"][0], result["documents"][0], result["metadatas"][0], strict=True
        ):
            part = eligible.get(key)
            if part is None or part.text != text or _metadata(part) != meta:
                raise IndexUnavailable("Filing evidence mismatch")
            hits.append(part)
        if len(hits) != min(limit, len(ids)) or self._versions(company_id, at) != versions:
            raise IndexUnavailable("Filing index incomplete or changed during search")
        return hits
