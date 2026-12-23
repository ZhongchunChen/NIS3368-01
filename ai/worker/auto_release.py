"""Online indexing inside the sole embedded Chroma owner. No activation rights."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.services.faculty_repo import MySQLFacultyRepository
from app.services.llm_client import OpenAICompatibleLLMClient
from worker.index_release import documents, text_hash, verify_collection, validate_release


def load_projection(cfg, key):
    with MySQLFacultyRepository(cfg)._connect() as db, db.cursor() as cur:
        cur.execute("""SELECT batch_revision,projection,projection_checksum
                       FROM data_releases WHERE release_id=%s AND ranking_version='cs-v2.0'
                       AND index_collection=%s""", (key, "jl_" + key))
        row = cur.fetchone()
        cur.execute("SELECT release_id FROM active_release WHERE slot=1")
        active = cur.fetchone()
    if not row or hashlib.sha256(row["projection"]).hexdigest() != row["projection_checksum"]:
        raise ValueError("unverified release")
    with gzip.GzipFile(fileobj=io.BytesIO(row["projection"])) as f:
        raw = f.read((128 << 20) + 1)
    revision = "auto-" + hashlib.sha256(cfg.llm_embedding_model.encode() + b"\0" + raw).hexdigest()[:40]
    if len(raw) > 128 << 20 or row["batch_revision"] != revision:
        raise ValueError("invalid automatic revision")
    data = json.loads(raw)
    validate_release(key, revision, data)
    if data["rankingVersion"] != "cs-v2.0" or not 1900 <= data["firstYear"] <= data["lastYear"] <= 2200:
        raise ValueError("invalid CS window")
    for e in data["entries"]:
        if (e["disciplineId"] != "cs" or e["appointmentId"] != "cs__" + e["advisor"]["id"]
                or e["advisor"].get("mock")):
            raise ValueError("invalid appointment")
    return data, active and active["release_id"]


def reserve(cfg, count):
    """Persist before submitting, including ambiguous network failures and retries."""
    if not count:
        return
    limit = int(os.getenv("V2_EMBED_DAILY_DOCUMENTS", "0"))
    day = datetime.now(ZoneInfo(cfg.timezone)).date().isoformat()
    db = sqlite3.connect(Path(cfg.chroma_persist_dir) / "publication_budget.sqlite")
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, docs INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO usage VALUES (?,0)", (day,))
            if not db.execute("UPDATE usage SET docs=docs+? WHERE day=? AND docs+?<=?",
                              (count, day, count, limit)).rowcount:
                raise OverflowError("daily embedding allowance exceeded")
    finally:
        db.close()


def matching_vectors(col, docs, *, vectors=False):
    result = {}
    for i in range(0, len(docs), 256):
        block = dict(docs[i:i+256])
        rows = col.get(ids=list(block), include=["metadatas", "embeddings"] if vectors else ["metadatas"])
        for j, (ident, meta) in enumerate(zip(rows["ids"], rows["metadatas"], strict=True)):
            if meta and meta.get("appointment") == ident and meta.get("text_sha256") == text_hash(block[ident]):
                result[ident] = rows["embeddings"][j].tolist() if vectors else True
    return result


def index(cfg, key):
    import chromadb
    data, previous = load_projection(cfg, key)
    docs = list(documents(data))
    if not docs:
        raise ValueError("no research evidence")
    model = cfg.llm_embedding_model
    store = chromadb.PersistentClient(path=cfg.chroma_persist_dir)
    meta = {"model": model, "hnsw:space": "cosine", "expected": len(docs)}
    if previous == key:
        col = store.get_collection("jl_" + key)
        verify_collection(col, docs, model)
        return dict(releaseId=key, appointments=len(data["entries"]), documents=len(docs), embedded=0, model=model)
    col = store.get_or_create_collection("jl_" + key, metadata=meta)
    if any(col.metadata.get(k) != v for k, v in meta.items()):
        raise ValueError("conflicting collection")
    done = matching_vectors(col, docs)
    if len(done) != col.count():
        raise ValueError("inconsistent staged collection")
    missing = [(k, t) for k, t in docs if k not in done]
    copied = {}
    if previous and missing:
        try:
            old = store.get_collection("jl_" + previous)
        except chromadb.errors.NotFoundError:
            old = None
        if old is not None and old.metadata.get("model") == model:
            copied = matching_vectors(old, missing, vectors=True)
    changed = [(k, t) for k, t in missing if k not in copied]
    if changed and not cfg.embedding_configured:
        raise ValueError("embedding provider not configured")
    reserve(cfg, len(changed))
    client = OpenAICompatibleLLMClient(cfg, max_retries=0)
    for items, reuse in [([(k, t) for k, t in missing if k in copied], True), (changed, False)]:
        for i in range(0, len(items), 20):
            batch = items[i:i+20]
            vectors = ([copied[k] for k, _ in batch] if reuse else
                       client.embed_texts([t for _, t in batch]))
            col.add(ids=[k for k, _ in batch], embeddings=vectors,
                    metadatas=[{"appointment": k, "text_sha256": text_hash(t)} for k, t in batch])
    verify_collection(col, docs, model)
    return dict(releaseId=key, appointments=len(data["entries"]), documents=len(docs),
                embedded=len(changed), model=model)
