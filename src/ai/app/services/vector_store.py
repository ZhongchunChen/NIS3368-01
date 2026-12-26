"""ChromaDB and in-memory vector store abstractions keyed by (snapshot_date, faculty_id)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
from typing import Protocol


COLLECTION_NAME = "jiaoliu_faculty_vectors"


def make_vector_doc_id(snapshot_date: str, faculty_id: str) -> str:
    """Stable document ID binding each vector strictly to (snapshot_date, faculty_id)."""
    return f"{snapshot_date}:{faculty_id}"


@dataclass(frozen=True)
class VectorRecord:
    doc_id: str
    snapshot_date: str
    faculty_id: str
    school_key: str
    role_group: str
    content_hash: str
    document: str
    embedding: list[float]
    model: str = ""


@dataclass(frozen=True)
class VectorHit:
    faculty_id: str
    school_key: str
    score: float


class VectorStore(Protocol):
    def get_existing_hashes(self, snapshot_date: str) -> dict[str, str]: ...
    def upsert_records(self, records: list[VectorRecord]) -> None: ...
    def delete_ids(self, doc_ids: list[str]) -> int: ...
    def query(
        self,
        snapshot_date: str,
        embedding: list[float],
        top_k: int = 20,
        school_key: str | None = None,
    ) -> list[VectorHit]: ...


class ChromaVectorStore:
    """Persistent embedded ChromaDB index (derived from MySQL; freely rebuildable)."""

    def __init__(self, persist_dir: str, collection_name: str = COLLECTION_NAME) -> None:
        self._persist_dir = persist_dir
        self._collection_name = collection_name
        self._client = None
        self._collection = None
        self._lock = threading.RLock()

    def _get_collection(self):
        with self._lock:
            if self._collection is not None:
                return self._collection
            import chromadb  # type: ignore

            self._client = chromadb.PersistentClient(path=self._persist_dir)
            self._collection = self._client.get_or_create_collection(
                name=self._collection_name,
                metadata={"hnsw:space": "cosine"},
            )
            return self._collection

    def get_existing_hashes(self, snapshot_date: str) -> dict[str, str]:
        with self._lock:
            result = self._get_collection().get(
                where={"snapshot_date": snapshot_date},
                include=["metadatas"],
            )
        ids = result.get("ids") or []
        metas = result.get("metadatas") or []
        hashes: dict[str, str] = {}
        for doc_id, meta in zip(ids, metas):
            if isinstance(meta, dict) and meta.get("content_hash"):
                hashes[str(doc_id)] = str(meta["content_hash"])
            else:
                hashes[str(doc_id)] = ""
        return hashes

    def reusable(self, hashes: list[str]) -> dict[str, list[float]]:
        """A digest includes the model and the exact sanitized provider input."""
        with self._lock:
            rows = self._get_collection().get(where={"content_hash": {"$in": hashes}},
                                              include=["embeddings", "metadatas"], limit=len(hashes)*2)
        return {meta["content_hash"]: vec.tolist()
                for meta, vec in zip(rows["metadatas"], rows["embeddings"], strict=True)}

    def upsert_records(self, records: list[VectorRecord]) -> None:
        if not records:
            return
        with self._lock:
            self._get_collection().upsert(
                ids=[r.doc_id for r in records],
                embeddings=[r.embedding for r in records],
                documents=[r.document for r in records],
                metadatas=[
                    {
                        "snapshot_date": r.snapshot_date,
                        "faculty_id": r.faculty_id,
                        "school_key": r.school_key,
                        "role_group": r.role_group,
                        "content_hash": r.content_hash,
                        "model": r.model,
                    }
                    for r in records
                ],
            )

    def delete_ids(self, doc_ids: list[str]) -> int:
        if not doc_ids:
            return 0
        with self._lock:
            self._get_collection().delete(ids=doc_ids)
        return len(doc_ids)

    def query(
        self,
        snapshot_date: str,
        embedding: list[float],
        top_k: int = 20,
        school_key: str | None = None,
    ) -> list[VectorHit]:
        where: dict = {"snapshot_date": snapshot_date}
        if school_key:
            where = {"$and": [{"snapshot_date": snapshot_date}, {"school_key": school_key}]}

        with self._lock:
            res = self._get_collection().query(
                query_embeddings=[embedding],
                n_results=top_k,
                where=where,
                include=["metadatas", "distances"],
            )
        metas_list = (res.get("metadatas") or [[]])[0]
        dists_list = (res.get("distances") or [[]])[0]
        hits: list[VectorHit] = []
        for meta, dist in zip(metas_list, dists_list):
            if not isinstance(meta, dict) or not meta.get("faculty_id"):
                continue
            # Chroma cosine distance = 1 - cosine_similarity.
            similarity = 1.0 - float(dist)
            hits.append(
                VectorHit(
                    faculty_id=str(meta["faculty_id"]),
                    school_key=str(meta.get("school_key", "")),
                    score=similarity,
                )
            )
        return hits


class InMemoryVectorStore:
    """Deterministic cosine-similarity vector store for offline unit tests."""

    def __init__(self) -> None:
        self._records: dict[str, VectorRecord] = {}

    def get_existing_hashes(self, snapshot_date: str) -> dict[str, str]:
        return {
            rec.doc_id: rec.content_hash
            for rec in self._records.values()
            if rec.snapshot_date == snapshot_date
        }

    def upsert_records(self, records: list[VectorRecord]) -> None:
        for rec in records:
            self._records[rec.doc_id] = rec

    def delete_ids(self, doc_ids: list[str]) -> int:
        removed = 0
        for doc_id in doc_ids:
            if self._records.pop(doc_id, None) is not None:
                removed += 1
        return removed

    def query(
        self,
        snapshot_date: str,
        embedding: list[float],
        top_k: int = 20,
        school_key: str | None = None,
    ) -> list[VectorHit]:
        scored: list[VectorHit] = []
        for rec in self._records.values():
            if rec.snapshot_date != snapshot_date:
                continue
            if school_key and rec.school_key != school_key:
                continue
            scored.append(
                VectorHit(
                    faculty_id=rec.faculty_id,
                    school_key=rec.school_key,
                    score=_cosine_similarity(embedding, rec.embedding),
                )
            )
        scored.sort(key=lambda h: (-h.score, h.faculty_id))
        return scored[:top_k]

    def __len__(self) -> int:
        return len(self._records)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)
