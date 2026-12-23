"""Offline publication step. Stop embedded Chroma readers before running."""
import argparse
import hashlib
from collections import Counter
import json
from pathlib import Path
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
    validate_release(key, revision, data)
    return key, data


def validate_release(key, revision, data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if (not re.fullmatch("[a-z0-9_-]{1,64}", revision)
            or hashlib.sha256(raw + revision.encode()).hexdigest()[:32] != key):
        raise ValueError("invalid release")
    ids = [e["appointmentId"] for e in data["entries"]]
    if len(set(ids)) != len(ids) or not all(re.fullmatch("[a-z0-9_-]{1,96}", k) for k in ids):
        raise ValueError("invalid appointment identifiers")


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def verify_collection(col, docs, model):
    metadata = col.metadata or {}
    if (metadata.get("model") != model or metadata.get("expected") != len(docs)
            or col.count() != len(docs) or metadata.get("hnsw:space") != "cosine"):
        raise ValueError("index configuration or count mismatch")
    for start in range(0, len(docs), 256):
        expected = dict(docs[start:start+256])
        result = col.get(ids=list(expected), include=["metadatas"])
        if sorted(result["ids"]) != sorted(expected):
            raise ValueError("index membership mismatch")
        for ident, info in zip(result["ids"], result["metadatas"], strict=True):
            if (not info or info.get("appointment") != ident
                    or info.get("text_sha256") != text_hash(expected[ident])):
                raise ValueError("index attribution or document mismatch")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report counts without model or storage access")
    mode.add_argument("--verify", action="store_true", help="audit an existing collection without embedding")
    args = parser.parse_args()
    key, data = verified_release(args.source)
    cfg = load_settings()
    docs = list(documents(data))
    if not docs:
        raise ValueError("no research evidence")
    if args.dry_run:
        print(json.dumps({
            "releaseId": key, "model": cfg.llm_embedding_model, "appointments": len(data["entries"]),
            "documents": len(docs), "characters": sum(len(text) for _, text in docs),
            "byDiscipline": Counter(e["disciplineId"] for e in data["entries"]),
        }, ensure_ascii=False))
        return

    import chromadb
    store = chromadb.PersistentClient(path=cfg.chroma_persist_dir)
    if args.verify:
        col = store.get_collection("jl_" + key)
    else:
        client = OpenAICompatibleLLMClient(cfg)
        col = store.create_collection("jl_" + key, metadata={
            "model": cfg.llm_embedding_model, "hnsw:space": "cosine", "expected": len(docs)})
        for i in range(0, len(docs), 64):
            chunk = docs[i:i+64]
            col.add(ids=[ident for ident, _ in chunk],
                    embeddings=client.embed_texts([text for _, text in chunk]),
                    metadatas=[{"appointment": ident, "text_sha256": text_hash(text)} for ident, text in chunk])
    verify_collection(col, docs, cfg.llm_embedding_model)
    print(key, col.count())


if __name__ == "__main__":
    main()
