"""Idempotent offline worker syncing MySQL faculty snapshots into ChromaDB.

Tracks changes via in-memory SHA-256 content hashes stored in Chroma metadata,
without writing back to MySQL or assuming a `need_vector_sync` column.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import sys

from app.config import load_settings
from app.services.faculty_repo import (
    FacultyReadRepository,
    MySQLFacultyRepository,
    build_embedding_text,
    compute_content_hash,
)
from app.services.llm_client import LLMClient, OpenAICompatibleLLMClient
from app.services.vector_store import (
    ChromaVectorStore,
    VectorRecord,
    VectorStore,
    make_vector_doc_id,
)


@dataclass(frozen=True)
class SyncSummary:
    snapshot_date: str
    total_faculty: int
    upserted: int
    skipped_unchanged: int
    deleted: int = 0


def sync_snapshot_vectors(
    snapshot_date: str | None,
    *,
    repo: FacultyReadRepository,
    llm_client: LLMClient,
    vector_store: VectorStore,
    batch_size: int = 64,
) -> SyncSummary:
    """Idempotently embed, upsert, and prune faculty profiles for one snapshot in Chroma."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    resolved_date = repo.resolve_snapshot_date(snapshot_date)
    docs = repo.load_snapshot_documents(resolved_date)
    existing_hashes = vector_store.get_existing_hashes(resolved_date)

    current_ids: set[str] = set()
    pending: list[tuple[str, str, str, object]] = []
    skipped = 0
    for doc in docs:
        doc_id = make_vector_doc_id(resolved_date, doc.faculty_id)
        current_ids.add(doc_id)
        emb_text = build_embedding_text(doc)
        content_hash = compute_content_hash(emb_text)
        if existing_hashes.get(doc_id) == content_hash:
            skipped += 1
            continue
        pending.append((doc_id, emb_text, content_hash, doc))

    upserted = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        texts = [item[1] for item in batch]
        vectors = llm_client.embed_texts(texts)
        if len(vectors) != len(batch):
            raise RuntimeError("embedding provider returned mismatched batch length")

        records: list[VectorRecord] = []
        for (doc_id, emb_text, content_hash, doc_obj), vec in zip(batch, vectors):
            records.append(
                VectorRecord(
                    doc_id=doc_id,
                    snapshot_date=resolved_date,
                    faculty_id=doc_obj.faculty_id,  # type: ignore[attr-defined]
                    school_key=doc_obj.school_key,  # type: ignore[attr-defined]
                    role_group=doc_obj.role_group,  # type: ignore[attr-defined]
                    content_hash=content_hash,
                    document=emb_text,
                    embedding=vec,
                )
            )
        vector_store.upsert_records(records)
        upserted += len(records)

    stale_ids = sorted(doc_id for doc_id in existing_hashes if doc_id not in current_ids)
    deleted = 0
    for start in range(0, len(stale_ids), batch_size):
        deleted += vector_store.delete_ids(stale_ids[start : start + batch_size])

    return SyncSummary(
        snapshot_date=resolved_date,
        total_faculty=len(docs),
        upserted=upserted,
        skipped_unchanged=skipped,
        deleted=deleted,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync MySQL faculty snapshot vectors into ChromaDB.")
    parser.add_argument("--snapshot-date", default=None, help="Target YYYY-MM-DD snapshot date (defaults to latest).")
    parser.add_argument("--batch-size", type=int, default=64, help="Embedding batch size (default: 64).")
    args = parser.parse_args(argv)

    settings = load_settings()
    repo = MySQLFacultyRepository(settings)
    llm_client = OpenAICompatibleLLMClient(settings)
    vector_store = ChromaVectorStore(settings.chroma_persist_dir)

    summary = sync_snapshot_vectors(
        args.snapshot_date,
        repo=repo,
        llm_client=llm_client,
        vector_store=vector_store,
        batch_size=args.batch_size,
    )
    print(
        f"Synced snapshot {summary.snapshot_date}: total={summary.total_faculty} "
        f"upserted={summary.upserted} skipped={summary.skipped_unchanged} deleted={summary.deleted}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
