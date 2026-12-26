"""Smoke-test only. Use a fresh directory and the synthetic test release."""
import json
import os
from tempfile import TemporaryDirectory


class LocalModel:
    def __init__(self, *args, **kwargs):
        pass

    def embed_texts(self, texts):
        assert all("robotics" in t for t in texts)
        return [[1., 0.] for _ in texts]

    def complete_json(self, system, prompt, validator):
        if '"items"' in system:
            evidence = json.loads(prompt.splitlines()[1])["evidence"]
            return validator(json.dumps({"items": [
                dict(id=k, quote=v, text="共同方向为机器人研究") for k, v in evidence.items()]}))
        assert "Synthetic research" in prompt
        if "Synthetic research refund" in prompt and "Bob Lee" in prompt:
            from app.services.llm_client import LLMUpstreamError
            raise LLMUpstreamError("synthetic interruption")
        return validator(json.dumps(dict(template_id="first_contact", subject="Research inquiry",
                                         body="Synthetic research via local model")))


if __name__ == "__main__":
    import uvicorn
    with TemporaryDirectory() as tmp:
        os.environ.update(APP_ENV="test", CHROMA_PERSIST_DIR=tmp, ANONYMIZED_TELEMETRY="FALSE",
                          VECTOR_SYNC_ENABLED="false", LLM_API_KEY="", EMBEDDING_API_KEY="",
                          LLM_API_BASE_URL="http://127.0.0.1:1", EMBEDDING_API_BASE_URL="http://127.0.0.1:1")
        from app.routers import release_drafts, retrieval
        from app.config import load_settings
        from app.services.vector_store import ChromaVectorStore, VectorRecord
        day = "2026-12-07"
        ChromaVectorStore(tmp).upsert_records([
            VectorRecord(f"{day}:{key}", day, key, "", "", "hash", "robotics", [1., 0.],
                         load_settings().llm_embedding_model)
            for key in ("stanford-alice-chen", "stanford-bob-lee", "mit-carol-wang")
        ])
        release_drafts.OpenAICompatibleLLMClient = LocalModel
        retrieval.OpenAICompatibleLLMClient = LocalModel
        uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ["AI_SERVICE_PORT"]), access_log=False)
