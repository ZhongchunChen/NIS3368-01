"""Offline publication step. Stop embedded Chroma readers before running."""
import hashlib
import json
from pathlib import Path
import sys
import re

from app.config import load_settings
from app.services.llm_client import OpenAICompatibleLLMClient
from app.services.pii_redactor import redact_pii


def documents(data):
    for e in data["entries"]:
        titles = [p["title"] for p in e["advisor"]["papers"] if p.get("kind") != "other"]
        text = redact_pii("\n".join([e["research"], *titles])[:4000]).text.strip()
        if text:
            yield e["appointmentId"], text


def verified_release(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    key = data.pop("releaseId")
    revision = data.pop("batchRevision")
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if (not re.fullmatch("[a-z0-9_-]{1,64}", revision)
            or hashlib.sha256(raw + revision.encode()).hexdigest()[:32] != key):
        raise ValueError("invalid release")
    ids = [e["appointmentId"] for e in data["entries"]]
    if len(set(ids)) != len(ids) or not all(re.fullmatch("[a-z0-9_-]{1,96}", k) for k in ids):
        raise ValueError("invalid appointment identifiers")
    return key, data


def main():
    import chromadb
    key, data = verified_release(Path(sys.argv[1]))
    cfg = load_settings()
    client = OpenAICompatibleLLMClient(cfg)
    docs = list(documents(data))
    if not docs:
        raise ValueError("no research evidence")
    store = chromadb.PersistentClient(path=cfg.chroma_persist_dir)
    col = store.create_collection("jl_" + key, metadata={
        "model": cfg.llm_embedding_model, "hnsw:space": "cosine", "expected": len(docs)})
    for i in range(0, len(docs), 64):
        ids, text = zip(*docs[i:i+64])
        col.add(ids=list(ids), embeddings=client.embed_texts(list(text)),
                metadatas=[{"appointment": k} for k in ids])
    if col.count() != len(docs):
        raise RuntimeError("incomplete index")
    print(key, col.count())


if __name__ == "__main__":
    main()
