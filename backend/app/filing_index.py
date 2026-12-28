"""Search only registered filing paragraphs. No model calls or news writes during search."""

import hashlib
import json
import math
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict
from itertools import batched
from pathlib import Path

from .company_knowledge import Paragraph, load_version, versions_at
from .db import Database, time_of
from .sec_annual import record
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

    def _receipt(self, part):
        name = hashlib.sha256(
            json.dumps([part.company_id, part.document_id, part.document_version]).encode()
        ).hexdigest()
        return self.path / "verified" / (name + ".json")

    def _spare(self, receipt):
        return self.db.path.with_name(self.db.path.name + ".filings") / "checksums" / receipt.name

    def _seal(self, receipt, sums):
        payload = [receipt.name, self.collection.metadata, sums]
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def _save_spare(self, receipt, sums):
        if self.db.path.name == "news.sqlite3":
            record(self._spare(receipt), {"sums": sums, "digest": self._seal(receipt, sums)})

    def recover_receipt(self, parts):
        """Restore only an earlier reference, never build a new one from unchecked vectors."""
        if self.db.path.name != "news.sqlite3":
            return
        path = self._receipt(parts[0])
        spare = self._spare(path)
        if path.exists() or not spare.is_file():
            return
        data = json.loads(spare.read_bytes())
        sums = data["sums"]
        if data["digest"] != self._seal(path, sums):
            raise IndexUnavailable("Damaged backup checksums")
        record(path, sums)
        return True

    def preserve_receipt(self, parts, verified):
        if self.db.path.name != "news.sqlite3":
            return
        path = self._receipt(parts[0])
        sums = {key: self._digest(v) for key, v in verified.items()}
        try:
            data = json.loads(self._spare(path).read_bytes())
            if data == {"sums": sums, "digest": self._seal(path, sums)}:
                return
        except (FileNotFoundError, ValueError):
            pass
        self._save_spare(path, sums)

    def inspect_parts(self, parts):
        """Return verified rows and per-ID failures for one registered version."""
        wanted = {_id(p): p for p in parts}
        path = self._receipt(parts[0])
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(saved, dict)
                or not saved
                or not saved.keys() <= wanted.keys()
                or any(
                    not isinstance(s, str) or not re.fullmatch("[0-9a-f]{64}", s) for s in saved.values()
                )
            ):
                raise ValueError
        except FileNotFoundError:
            saved = None  # Empty index or legacy trial. Never accept unverified service vectors.
        except (ValueError, OSError) as exc:
            raise IndexUnavailable("Unreadable vector checksums") from exc
        rows = self.collection.get(ids=list(wanted), include=["documents", "metadatas", "embeddings"])
        if saved is None and rows["ids"] and self.db.path.name == "news.sqlite3":
            raise IndexUnavailable("No trusted vector checksums")
        valid = {}
        errors = dict.fromkeys(wanted, "missing")
        for key, text, meta, vector in zip(
            rows["ids"], rows["documents"], rows["metadatas"], rows["embeddings"], strict=True
        ):
            part = wanted[key]
            if text != part.text or meta != _metadata(part):
                errors[key] = "evidence"
            elif len(vector) != self.dimension or not math.isclose(math.hypot(*vector), 1, abs_tol=1e-5):
                errors[key] = "vector"
            elif saved is not None and saved.get(key) != self._digest(vector):
                errors[key] = "checksum"
            else:
                valid[key] = vector
                del errors[key]
        return valid, errors

    @staticmethod
    def _digest(vector):
        return hashlib.sha256(vector.astype("<f4", copy=False).tobytes()).hexdigest()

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
        progress: Callable[[int], None] | None = None,
    ) -> int:
        """Write one complete registered version. Return the number of rows written."""
        if type(batch_size) is not int or not 1 <= batch_size <= 32:
            raise ValueError("Expected batch size 1..32")
        parts = load_version(self.db, version, company_id=company_id, document_id=document_id)
        valid, errors = self.inspect_parts(parts)
        receipt = self._receipt(parts[0])
        sums = {key: self._digest(v) for key, v in valid.items()}
        if not errors:
            if not receipt.exists():
                record(receipt, sums)
            return 0
        pending = [(_id(p), p) for p in parts if _id(p) in errors]
        cache = {}
        prior = (document_id, version - 1) if version > 1 else reuse_from
        if prior:
            old_parts = load_version(self.db, prior[1], company_id=company_id, document_id=prior[0])
            previous, _ = self.inspect_parts(old_parts)
            cache.update({p.text: previous[_id(p)].tolist() for p in old_parts if _id(p) in previous})
        cache.update({p.text: valid[_id(p)].tolist() for p in parts if _id(p) in valid})
        # Keep completed batches if the provider stops mid-filing. Search requires every ID.
        for batch in batched(pending, batch_size):
            missing = list(dict.fromkeys(p.text for _, p in batch if p.text not in cache))
            if missing:
                new = embed_batch(missing) if embed_batch else [embed(text) for text in missing]
                for text, vector in zip(missing, new, strict=True):
                    cache[text] = self._vector(vector)
            vectors = [cache[p.text] for _, p in batch]
            # Chroma merges metadata on update. Replace damaged evidence completely.
            dirty = [key for key, _ in batch if errors[key] == "evidence"]
            if dirty:
                self.collection.delete(ids=dirty)
            self.collection.upsert(
                ids=[key for key, _ in batch],
                documents=[p.text for _, p in batch],
                metadatas=[_metadata(p) for _, p in batch],
                embeddings=vectors,
            )
            stored = self.collection.get(ids=[key for key, _ in batch], include=["embeddings"])
            actual = dict(zip(stored["ids"], stored["embeddings"], strict=True))
            for (key, _), vector in zip(batch, vectors, strict=True):
                if key not in actual or not math.dist(actual[key], vector) < 1e-5:
                    raise IndexUnavailable("Vector readback mismatch")
                sums[key] = self._digest(actual[key])
            record(receipt, sums)
            self._save_spare(receipt, sums)
            if progress:
                progress(len(sums))
        return len(pending)

    def _versions(self, company_id, at):
        with self.db.transaction() as c:
            return versions_at(c, company_id, at)

    def search(
        self, vector: Sequence[float], *, company_id: str, event_at: str, limit: int = 5, rank_for=None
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
                parts = load_version(
                    self.db, row["document_version"], company_id=company_id, document_id=doc_id
                )
                _, errors = self.inspect_parts(parts)
                if errors:
                    raise IndexUnavailable("Incomplete or damaged filing index")
                eligible.update({_id(p): p for p in parts})
        except (OSError, ValueError, LookupError) as exc:
            raise IndexUnavailable("Cannot verify filing snapshot") from exc
        ids = list(eligible)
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
        if rank_for is not None:
            from .quality import rank

            if rank_for.company_id != company_id or time_of(rank_for.published_at) != at:
                raise IndexUnavailable("Mismatched query context")
            return rank(rank_for, hits, list(eligible.values()), limit)
        return hits
