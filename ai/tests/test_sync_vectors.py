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
