"""Offline publication step. Stop embedded Chroma readers before running."""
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


def main():
    import chromadb
    data = json.loads(Path(sys.argv[1]).read_text())
    key = data["releaseId"]
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("invalid release")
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
