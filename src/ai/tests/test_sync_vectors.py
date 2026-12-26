"""Idempotency and incremental-sync tests for worker.sync_vectors."""

from app.services.faculty_repo import FacultyDocument, PaperRef
from app.services.vector_store import InMemoryVectorStore
from worker.sync_vectors import sync_snapshot_vectors


class _FakeRepo:
    def __init__(self, docs: list[FacultyDocument]) -> None:
        self.docs = docs

    def resolve_snapshot_date(self, raw_date: str | None = None) -> str:
        return raw_date or "2026-12-07"

    def load_snapshot_documents(self, snapshot_date: str) -> list[FacultyDocument]:
        return [d for d in self.docs if d.snapshot_date == snapshot_date]

    def load_faculty_documents(self, snapshot_date: str, faculty_ids: list[str]) -> dict[str, FacultyDocument]:
        return {d.faculty_id: d for d in self.docs if d.snapshot_date == snapshot_date and d.faculty_id in faculty_ids}


class _FakeEmbedder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        out: list[list[float]] = []
        for t in texts:
            lower = t.lower()
            out.append(
                [
                    1.0 if "language" in lower or "nlp" in lower else 0.0,
                    1.0 if "vision" in lower else 0.0,
                    1.0 if "robotics" in lower else 0.0,
                ]
            )
        return out

    def complete_json(self, system_prompt, user_prompt, validator):
        raise NotImplementedError


def _sample_docs() -> list[FacultyDocument]:
    return [
        FacultyDocument(
            snapshot_date="2026-12-07",
            faculty_id="stanford-alice-chen",
            school_key="stanford",
            school_name_en="Stanford University",
            name="Alice Chen",
            title="Associate Professor",
            role_group="faculty",
            topics=("Natural language processing",),
            papers=(PaperRef("conf/acl/Chen2025", "Mock Language Models", 2025, "ACL"),),
        ),
        FacultyDocument(
            snapshot_date="2026-12-07",
            faculty_id="stanford-bob-lee",
            school_key="stanford",
            school_name_en="Stanford University",
            name="Bob Lee",
            title="Assistant Professor",
            role_group="faculty",
            topics=("Computer vision",),
        ),
        FacultyDocument(
            snapshot_date="2026-12-07",
            faculty_id="mit-carol-wang",
            school_key="mit",
            school_name_en="Massachusetts Institute of Technology",
            name="Carol Wang",
            title="Professor",
            role_group="faculty",
            topics=("Robotics",),
        ),
    ]


def test_sync_snapshot_vectors_is_idempotent_and_incremental():
    docs = _sample_docs()
    repo = _FakeRepo(docs)
    embedder = _FakeEmbedder()
    store = InMemoryVectorStore()

    # First run embeds and upserts all 3 records
    s1 = sync_snapshot_vectors("2026-12-07", repo=repo, llm_client=embedder, vector_store=store, batch_size=2)
    assert s1.total_faculty == 3
    assert s1.upserted == 3
    assert s1.skipped_unchanged == 0
    assert len(store) == 3
    assert len(embedder.calls) == 2  # batch_size=2 -> 2 + 1

    # Second identical run is completely idempotent (0 upserts, 0 new embed calls)
    s2 = sync_snapshot_vectors("2026-12-07", repo=repo, llm_client=embedder, vector_store=store, batch_size=2)
    assert s2.upserted == 0
    assert s2.skipped_unchanged == 3
    assert len(embedder.calls) == 2

    # Updating 1 advisor's papers re-embeds ONLY that 1 advisor
    docs[1] = FacultyDocument(
        snapshot_date="2026-12-07",
        faculty_id="stanford-bob-lee",
        school_key="stanford",
        school_name_en="Stanford University",
        name="Bob Lee",
        title="Assistant Professor",
        role_group="faculty",
        topics=("Computer vision", "Multimodal learning"),
    )
    s3 = sync_snapshot_vectors("2026-12-07", repo=repo, llm_client=embedder, vector_store=store, batch_size=2)
    assert s3.upserted == 1
    assert s3.skipped_unchanged == 2
    assert len(embedder.calls) == 3

    # Vector query scopes by snapshot_date and ranks NLP doc #1
    hits = store.query("2026-12-07", [1.0, 0.0, 0.0], top_k=5)
    assert hits[0].faculty_id == "stanford-alice-chen"
    assert store.query("2025-01-01", [1.0, 0.0, 0.0], top_k=5) == []


def test_sync_snapshot_vectors_prunes_removed_faculty_without_affecting_other_snapshots():
    docs = _sample_docs()
    docs.append(
        FacultyDocument(
            snapshot_date="2026-11-30",
            faculty_id="stanford-alice-chen",
            school_key="stanford",
            school_name_en="Stanford University",
            name="Alice Chen",
            title="Associate Professor",
            role_group="faculty",
            topics=("Natural language processing",),
        )
    )
    repo = _FakeRepo(docs)
    embedder = _FakeEmbedder()
    store = InMemoryVectorStore()

    sync_snapshot_vectors("2026-11-30", repo=repo, llm_client=embedder, vector_store=store)
    sync_snapshot_vectors("2026-12-07", repo=repo, llm_client=embedder, vector_store=store)
    assert len(store) == 4

    # Remove stanford-alice-chen from the refreshed 2026-12-07 snapshot
    repo.docs = [
        d for d in repo.docs if not (d.snapshot_date == "2026-12-07" and d.faculty_id == "stanford-alice-chen")
    ]
    res = sync_snapshot_vectors("2026-12-07", repo=repo, llm_client=embedder, vector_store=store)
    assert res.total_faculty == 2
    assert res.upserted == 0
    assert res.skipped_unchanged == 2
    assert res.deleted == 1

    # Stale vector must no longer appear in 2026-12-07 retrieval results
    dec_hits = [h.faculty_id for h in store.query("2026-12-07", [1.0, 0.0, 0.0], top_k=10)]
    assert "stanford-alice-chen" not in dec_hits
    assert len(dec_hits) == 2

    # Earlier snapshot remains untouched
    nov_hits = [h.faculty_id for h in store.query("2026-11-30", [1.0, 0.0, 0.0], top_k=10)]
    assert nov_hits == ["stanford-alice-chen"]


def test_bio_sync_snapshot_vectors_and_opt_in_gate(monkeypatch):
    from app.services import sync_service
    from worker.sync_vectors import SyncSummary

    class _BioRepo:
        def bio_documents(self):
            return "b" * 64, [
                FacultyDocument(
                    snapshot_date="2026-12-23",
                    faculty_id="stanford-bio-1",
                    school_key="stanford",
                    school_name_en="",
                    name="",
                    title="",
                    role_group="bio",
                    topics=("mouse cancer genetics", "小鼠", "肿瘤"),
                )
            ]

    store = InMemoryVectorStore()
    embedder = _FakeEmbedder()
    summary = sync_snapshot_vectors(None, repo=_BioRepo(), llm_client=embedder, vector_store=store, bio=True)
    assert summary.snapshot_date == "b" * 64
    assert summary.upserted == 1

    calls = []
    monkeypatch.setattr(sync_service, "sync_snapshot_vectors", lambda day, **kw: (calls.append(kw["bio"]), SyncSummary("ok", 0, 0, 0))[1])
    monkeypatch.setenv("V2_DISCIPLINES", "bio")
    monkeypatch.delenv("BIO_VECTOR_SYNC_ENABLED", raising=False)
    svc = sync_service.VectorSyncService(repo=_BioRepo(), llm_client=embedder, vector_store=store)
    assert svc.sync_once().snapshot_date == "disabled"
    assert calls == []
    monkeypatch.setenv("BIO_VECTOR_SYNC_ENABLED", "true")
    svc.sync_once()
    assert calls == [True]


def test_shared_live_vectors_limit_and_recall(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    import pytest
    from fastapi import HTTPException
    from app.config import load_settings
    from app.routers import retrieval
    from app.services.vector_store import ChromaVectorStore

    cfg = load_settings({"CHROMA_PERSIST_DIR": str(tmp_path), "EMBEDDING_MODEL": "local"})
    store = ChromaVectorStore(str(tmp_path))
    monkeypatch.setenv("V2_EMBED_DAILY_DOCUMENTS", "3")
    docs = _sample_docs()
    repo = _FakeRepo(docs)
    model = _FakeEmbedder()
    options = dict(repo=repo, llm_client=model, vector_store=store, settings=cfg)
    sync_snapshot_vectors("2026-12-07", **options)
    assert len(model.calls) == 1
    assert "Alice" not in str(model.calls)
    day = "2026-12-08"
    docs.extend([replace(d, snapshot_date=day) for d in docs])
    assert sync_snapshot_vectors(day, **options).upserted == 3
    assert len(model.calls) == 1
    docs[-1] = replace(docs[-1], topics=("changed",))
    with pytest.raises(OverflowError):
        sync_snapshot_vectors(day, **options)
    request = SimpleNamespace(state=SimpleNamespace(ai_deadline=None),
                              app=SimpleNamespace(state=SimpleNamespace(settings=cfg)))
    monkeypatch.setattr(retrieval, "_client", lambda cfg: model)
    payload = retrieval.Recall(text="language", ids=["cs__stanford-alice-chen", "cs__stanford-bob-lee"],
                               snapshots={"cs": day}, release="a"*32)
    hits = retrieval.recall(payload, request)["data"]["hits"]
    assert hits == pytest.approx({"cs__stanford-alice-chen": 1., "cs__stanford-bob-lee": 0.})
    payload.snapshots["cs"] = "2026-12-09"
    with pytest.raises(HTTPException) as exc:
        retrieval.recall(payload, request)
    assert exc.value.status_code == 409


def test_directory_visibility_does_not_authorize_new_vector_uploads(monkeypatch):
    from app.services import sync_service
    from worker.sync_vectors import SyncSummary

    calls = []

    def sync(day, **kwargs):
        calls.append(next((k for k in ("math", "micro", "bio") if kwargs[k]), "cs"))
        return SyncSummary("ok", 0, 0, 0)

    monkeypatch.setattr(sync_service, "sync_snapshot_vectors", sync)
    monkeypatch.delenv("V2_DISCIPLINES", raising=False)
    for prefix in ("CS", "MATH", "MICRO", "BIO"):
        monkeypatch.delenv(prefix + "_VECTOR_SYNC_ENABLED", raising=False)
    service = sync_service.VectorSyncService(repo=None, llm_client=None, vector_store=None)
    service.sync_once()
    assert calls == ["cs"]
    monkeypatch.setenv("CS_VECTOR_SYNC_ENABLED", "false")
    assert service.sync_once().snapshot_date == "disabled"
    assert service.sync_once("2026-12-23").snapshot_date == "disabled"
    monkeypatch.setenv("MATH_VECTOR_SYNC_ENABLED", "true")
    service.sync_once()
    assert calls == ["cs", "math"]
    monkeypatch.setenv("V2_DISCIPLINES", "cs")
    assert service.sync_once().snapshot_date == "disabled"
