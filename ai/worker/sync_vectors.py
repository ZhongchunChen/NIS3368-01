"""Idempotent offline worker syncing MySQL faculty snapshots into ChromaDB.

Tracks changes via in-memory SHA-256 content hashes stored in Chroma metadata,
without writing back to MySQL or assuming a `need_vector_sync` column.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import sys
import urllib.error
import urllib.request

from app.config import load_settings
from app.services.pii_redactor import redact_pii
from worker.budget import reserve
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
    settings=None,
    math=False,
    micro=False,
    bio=False,
) -> SyncSummary:
    """Idempotently embed, upsert, and prune faculty profiles for one snapshot in Chroma."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    if bio:
        resolved_date, docs = repo.bio_documents()
    elif micro:
        resolved_date, docs = repo.micro_documents()
    elif math:
        resolved_date, docs = repo.math_documents()
    else:
        resolved_date = repo.resolve_snapshot_date(snapshot_date)
        docs = repo.load_snapshot_documents(resolved_date)
    model = settings.llm_embedding_model if settings else ""
    existing_hashes = vector_store.get_existing_hashes(resolved_date)

    current_ids: set[str] = set()
    pending: list[tuple[str, str, str, object]] = []
    skipped = 0
    for doc in docs:
        doc_id = make_vector_doc_id(resolved_date, doc.faculty_id)
        current_ids.add(doc_id)
        emb_text = build_embedding_text(doc)
        if settings:
            # Only send research evidence and paper titles to the embedding provider.
            emb_text = redact_pii("\n".join([*doc.topics, *doc.statements,
                                              *(p.title for p in doc.papers[:5] if p.kind != "other")])[:4000]).text.strip()
            if not emb_text:
                current_ids.discard(doc_id)
                continue
        content_hash = compute_content_hash(model + "\0" + emb_text)
        if existing_hashes.get(doc_id) == content_hash:
            skipped += 1
            continue
        pending.append((doc_id, emb_text, content_hash, doc))

    upserted = 0
    if settings:
        batch_size = min(batch_size, 20)
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        cached = vector_store.reusable([item[2] for item in batch]) if isinstance(vector_store, ChromaVectorStore) else {}
        missing = [item for item in batch if item[2] not in cached]
        if settings:
            reserve(settings, len(missing))
        if missing:
            fresh = llm_client.embed_texts([item[1] for item in missing])
            cached.update(zip((item[2] for item in missing), fresh, strict=True))
        vectors = [cached[item[2]] for item in batch]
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
                    model=model,
                )
            )
        vector_store.upsert_records(records)
        upserted += len(records)

    stale_ids = sorted(doc_id for doc_id in existing_hashes if doc_id not in current_ids)
    deleted = 0
    for start in range(0, len(stale_ids), batch_size):
        deleted += vector_store.delete_ids(stale_ids[start : start + batch_size])

    return SyncSummary(
        snapshot_date=docs[0].snapshot_date if math and docs else resolved_date,
        total_faculty=len(docs),
        upserted=upserted,
        skipped_unchanged=skipped,
        deleted=deleted,
    )


def trigger_live_api_sync(
    *,
    api_url: str,
    internal_token: str,
    snapshot_date: str | None = None,
    timeout_seconds: int = 300,
) -> dict:
    """Trigger immediate in-process vector sync on a running `ai` service container."""
    endpoint = api_url.rstrip("/") + "/internal/v1/sync-vectors"
    payload = {} if snapshot_date is None else {"snapshot_date": snapshot_date}
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Internal-Token": internal_token,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync MySQL faculty snapshot vectors into ChromaDB.")
    parser.add_argument("--snapshot-date", default=None, help="Target YYYY-MM-DD snapshot date (defaults to latest).")
    parser.add_argument("--batch-size", type=int, default=64, help="Embedding batch size (default: 64).")
    parser.add_argument(
        "--trigger-api",
        action="store_true",
        help="Trigger sync inside the running AI service via POST /internal/v1/sync-vectors (recommended when AI server is running).",
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="Internal AI base URL for --trigger-api (defaults to http://127.0.0.1:<AI_SERVICE_PORT>).",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    if args.trigger_api:
        target_url = args.api_url or f"http://127.0.0.1:{settings.port}"
        try:
            body = trigger_live_api_sync(
                api_url=target_url,
                internal_token=settings.internal_api_token,
                snapshot_date=args.snapshot_date,
            )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            print(f"Sync API failed with HTTP {exc.code}: {detail}", file=sys.stderr)
            return 1
        data = body.get("data", {})
        print(
            f"Synced snapshot {data.get('snapshot_date')}: total={data.get('total_faculty')} "
            f"upserted={data.get('upserted')} skipped={data.get('skipped_unchanged')} "
            f"deleted={data.get('deleted')}"
        )
        return 0

    repo = MySQLFacultyRepository(settings)
    llm_client = OpenAICompatibleLLMClient(settings, max_retries=0)
    vector_store = ChromaVectorStore(settings.chroma_persist_dir)

    summary = sync_snapshot_vectors(
        args.snapshot_date,
        repo=repo,
        llm_client=llm_client,
        vector_store=vector_store,
        batch_size=args.batch_size,
        settings=settings,
    )
    print(
        f"Synced snapshot {summary.snapshot_date}: total={summary.total_faculty} "
        f"upserted={summary.upserted} skipped={summary.skipped_unchanged} deleted={summary.deleted}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
