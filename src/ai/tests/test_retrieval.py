import pytest
from app.routers.retrieval import scoped


def test_scoped():
    class Collection:
        def query(self, ids, **kwargs):
            return dict(ids=[ids], distances=[[int(i)/100 for i in ids]])
    hits = scoped(Collection(), [str(n) for n in range(150)], [1], 16)
    assert len(hits) == 100 and hits["0"] == 1 and hits["50"] == .5
    class Bad:
        def query(self, **kwargs):
            return dict(ids=[["outside"]], distances=[[0.]])
    with pytest.raises(ValueError):
        scoped(Bad(), ["a"], [1])


def test_recall_and_explanation_contract(monkeypatch):
    import json
    import sys
    from types import SimpleNamespace
    from app.routers import retrieval

    class Collection:
        metadata = {"model": "fake", "expected": 1}

        def get(self, ids, **kwargs):
            return {"ids": ids, "metadatas": [self.metadata]}

        def query(self, ids, **kwargs):
            return {"ids": [ids], "distances": [[.2]]}

    class Model:
        def embed_texts(self, texts):
            assert "private@example.org" not in texts[0]
            return [[0.1]]

        def complete_json(self, system, prompt, validator):
            assert "private@example.org" not in prompt
            return validator(json.dumps({"items": [
                dict(id="cs__a", quote="fake", text="unsupported"),
                dict(id="cs__z", quote="robotics", text="robotics match"),
            ]}))

    from app.config import load_settings
    cfg = load_settings({"APP_ENV": "test", "CHROMA_PERSIST_DIR": "/unused", "EMBEDDING_MODEL": "fake"})
    request = SimpleNamespace(state=SimpleNamespace(ai_deadline=None), app=SimpleNamespace(state=SimpleNamespace(settings=cfg)))
    monkeypatch.setattr(retrieval, "_client", lambda cfg: Model())
    db = SimpleNamespace(get_collection=lambda name: Collection())
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=lambda path: db))
    text = "robotics private@example.org"
    payload = retrieval.Recall(text=text, release="a"*32, snapshots={"cs": "2026-12-07"}, ids=["cs__z"])
    assert retrieval.recall(payload, request)["data"]["hits"] == {"cs__z": .8}
    payload = retrieval.Explain(text=text, evidence={"cs__a": "biology private@example.org", "cs__z": "robotics"})
    assert retrieval.explain(payload, request)["data"] == {"cs__z": "robotics match"}


def test_persistent_release(tmp_path, monkeypatch):
    """Exercise real Chroma storage, request auth and filters with local vectors."""
    import hashlib
    import json
    import sys
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.config import load_settings
    from app.routers import retrieval
    from worker import index_release

    monkeypatch.setenv("ANONYMIZED_TELEMETRY", "FALSE")
    pytest.importorskip("chromadb")
    cfg = load_settings({"APP_ENV": "test", "CHROMA_PERSIST_DIR": str(tmp_path / "db"),
                         "INTERNAL_API_TOKEN": "test-only-01234567890123456789",
                         "VECTOR_SYNC_ENABLED": "false"})
    entries = [dict(appointmentId="cs__" + k, disciplineId="cs", research=k, advisor={"papers": []})
               for k in ("robotics", "math", "art")]
    data = dict(entries=entries)
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(raw + b"r1").hexdigest()[:32]
    path = tmp_path / "release.json"
    path.write_text(json.dumps(dict(releaseId=key, batchRevision="r1", **data)))

    class LocalVectors:
        def embed_texts(self, texts):
            return [{"robotics": [1., 0.], "math": [0., 1.], "art": [.8, .6]}[t] for t in texts]

    monkeypatch.setattr(index_release, "load_settings", lambda: cfg)
    monkeypatch.setattr(index_release, "OpenAICompatibleLLMClient", lambda cfg: LocalVectors())
    monkeypatch.setattr(retrieval, "_client", lambda cfg: LocalVectors())
    monkeypatch.setattr(sys, "argv", ["index_release", str(path)])
    index_release.main()
    monkeypatch.setattr(sys, "argv", ["index_release", str(path), "--verify"])
    monkeypatch.setattr(index_release, "OpenAICompatibleLLMClient", lambda cfg: pytest.fail("unexpected AI call"))
    index_release.main()
    path.write_text(path.read_text().replace("math", "changed"))
    with pytest.raises(ValueError, match="invalid release"):
        index_release.verified_release(path)

    from app.services.vector_store import ChromaVectorStore, VectorRecord
    store = ChromaVectorStore(cfg.chroma_persist_dir)
    day = "2026-12-07"
    store.upsert_records([
        VectorRecord(f"{day}:{k}", day, k, "", "", "hash", k, LocalVectors().embed_texts([k])[0],
                     cfg.llm_embedding_model) for k in ("robotics", "math", "art")
    ])
    app = create_app(cfg, match_service=object(), draft_service=object(), sync_service=object())
    with TestClient(app) as client:
        url = "/internal/v2/recall"
        payload = dict(ids=["cs__art", "cs__math"], snapshots={"cs": day}, release=key, text="robotics")
        assert client.post(url, json=payload).status_code == 401
        headers = {"X-Internal-Token": cfg.internal_api_token}
        for budget, code in [("1", 504), ("bad", 400), ("60001", 400)]:
            assert client.post(url, json=payload, headers={**headers, "X-AI-Budget-Ms": budget}).status_code == code
        resp = client.post(url, json=payload, headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["hits"] == pytest.approx({"cs__art": .8, "cs__math": 0.})


        sid = "f" * 64
        store.upsert_records([VectorRecord(f"{sid}:art", sid, "art", "", "", "hash", "robotics",
                                           [1., 0.], cfg.llm_embedding_model)])
        payload.update(ids=["cs__art", "microelectronics__art"], snapshots={"cs": day, "microelectronics": sid})
        resp = client.post(url, json=payload, headers=headers)
        assert resp.json()["data"]["hits"] == pytest.approx({"cs__art": .8, "microelectronics__art": 1.})
        bio_sid = "e" * 64
        store.upsert_records([VectorRecord(f"{bio_sid}:art", bio_sid, "art", "", "", "hash", "robotics",
                                           [1., 0.], cfg.llm_embedding_model)])
        payload.update(ids=["cs__art", "bio__art"], snapshots={"cs": day, "bio": bio_sid})
        resp = client.post(url, json=payload, headers=headers)
        assert resp.json()["data"]["hits"] == pytest.approx({"cs__art": .8, "bio__art": 1.})
        payload["snapshots"]["microelectronics"] = "a" * 64
        payload["ids"] = ["cs__art", "microelectronics__art"]
        assert client.post(url, json=payload, headers=headers).status_code == 409


def test_draft_uses_only_projection(monkeypatch):
    import json
    from types import SimpleNamespace
    from app.config import load_settings
    from app.routers import release_drafts
    from app.schemas import ReleasedDraft

    class Chat:
        def complete_json(self, system, prompt, validator):
            assert "[preprint] Verified title" in prompt
            assert "private@example.org" not in prompt
            return validator(json.dumps(dict(subject="Inquiry", body="Hello", template_id="first_contact")))

    monkeypatch.setattr(release_drafts, "OpenAICompatibleLLMClient", lambda *a, **kw: Chat())
    request = SimpleNamespace(state=SimpleNamespace(ai_deadline=None), app=SimpleNamespace(state=SimpleNamespace(settings=load_settings({}))))
    data = ReleasedDraft(snapshot_date="2026-12-07", advisor_id="alice", experience="private@example.org",
                         profile=dict(release="a"*32, name="Alice Lee", title="Professor", school="Example",
                                      research="robotics private@example.org", works=[
                                          dict(kind="preprint", year=2026, title="Verified title")]))
    assert release_drafts.released_draft(data, request)["data"]["advisor_id"] == "alice"


def test_budget_stops_followup_blocks(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.services import request_budget
    from app.config import load_settings

    clock = [0.]
    monkeypatch.setattr(request_budget, "monotonic", lambda: clock[0])
    request = SimpleNamespace(state=SimpleNamespace(ai_deadline=3.5),
                              app=SimpleNamespace(state=SimpleNamespace(settings=load_settings({}))))
    assert request_budget.bounded_settings(request).llm_timeout_seconds == 3

    class Collection:
        def query(self, **kwargs):
            assert clock[0] == 0
            clock[0] += 4
            return {"ids": [["a"]], "distances": [[.3]]}

    with pytest.raises(HTTPException) as error:
        scoped(Collection(), ["a", "b"], [1], 1, deadline=3.5)
    assert error.value.status_code == 504


def test_micro_sync_requires_opt_in(monkeypatch):
    from app.services import sync_service
    from worker.sync_vectors import SyncSummary
    calls = []

    def sync(day, **kwargs):
        calls.append(kwargs["micro"])
        return SyncSummary("day", 0, 0, 0)

    monkeypatch.setattr(sync_service, "sync_snapshot_vectors", sync)
    monkeypatch.setenv("V2_DISCIPLINES", "cs,microelectronics")
    monkeypatch.delenv("MICRO_VECTOR_SYNC_ENABLED", raising=False)
    service = sync_service.VectorSyncService(repo=None, llm_client=None, vector_store=None)
    service.sync_once()
    assert calls == [False]
    monkeypatch.setenv("MICRO_VECTOR_SYNC_ENABLED", "true")
    service.sync_once()
    assert calls == [False, False, True]


def test_bio_sync_requires_opt_in(monkeypatch):
    from app.services import sync_service
    from worker.sync_vectors import SyncSummary
    calls = []

    def sync(day, **kwargs):
        calls.append(kwargs["bio"])
        return SyncSummary("day", 0, 0, 0)

    monkeypatch.setattr(sync_service, "sync_snapshot_vectors", sync)
    monkeypatch.setenv("V2_DISCIPLINES", "cs,bio")
    monkeypatch.delenv("BIO_VECTOR_SYNC_ENABLED", raising=False)
    service = sync_service.VectorSyncService(repo=None, llm_client=None, vector_store=None)
    service.sync_once()
    assert calls == [False]
    monkeypatch.setenv("BIO_VECTOR_SYNC_ENABLED", "true")
    service.sync_once()
    assert calls == [False, True, False]
