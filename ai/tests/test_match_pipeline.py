"""Unit tests for TwoStageMatchService PII redaction, grounding, and hallucination filtering."""

import json

from app.services.faculty_repo import FacultyDocument, PaperRef
from app.services.match_pipeline import TwoStageMatchService
from app.services.vector_store import InMemoryVectorStore
from worker.sync_vectors import sync_snapshot_vectors


class _StubRepo:
    def __init__(self, docs: list[FacultyDocument]) -> None:
        self._docs = docs

    def resolve_snapshot_date(self, raw_date: str | None = None) -> str:
        return raw_date or "2026-12-07"

    def load_snapshot_documents(self, snapshot_date: str) -> list[FacultyDocument]:
        return [d for d in self._docs if d.snapshot_date == snapshot_date]

    def load_faculty_documents(self, snapshot_date: str, faculty_ids: list[str]) -> dict[str, FacultyDocument]:
        return {d.faculty_id: d for d in self._docs if d.snapshot_date == snapshot_date and d.faculty_id in faculty_ids}


class _CapturingLLM:
    def __init__(self, rerank_payload: dict) -> None:
        self.embedded_inputs: list[str] = []
        self.last_user_prompt: str = ""
        self._payload = rerank_payload

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.embedded_inputs.extend(texts)
        return [[1.0, 0.0] if "language" in t.lower() else [0.0, 1.0] for t in texts]

    def complete_json(self, system_prompt: str, user_prompt: str, validator):
        self.last_user_prompt = user_prompt
        return validator(json.dumps(self._payload))


def test_two_stage_match_redacts_pii_and_filters_hallucinations():
    docs = [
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
            faculty_id="mit-carol-wang",
            school_key="mit",
            school_name_en="Massachusetts Institute of Technology",
            name="Carol Wang",
            title="Professor",
            role_group="faculty",
            topics=("Robotics",),
        ),
    ]

    repo = _StubRepo(docs)
    store = InMemoryVectorStore()

    # LLM returns 1 grounded advisor + 1 hallucinated advisor + 1 hallucinated paper citation
    llm = _CapturingLLM(
        {
            "items": [
                {
                    "advisor_id": "stanford-alice-chen",
                    "level": "related",
                    "reason": "Strong alignment on language models and NLP.",
                    "evidence": [
                        {"title": "Mock Language Models", "year": 2025},
                        {"title": "Hallucinated Paper Not In DBLP", "year": 2026},
                    ],
                },
                {
                    "advisor_id": "hallucinated-prof-999",
                    "level": "related",
                    "reason": "Invented advisor.",
                    "evidence": [],
                },
            ]
        }
    )

    sync_snapshot_vectors("2026-12-07", repo=repo, llm_client=llm, vector_store=store)
    llm.embedded_inputs.clear()

    svc = TwoStageMatchService(repo=repo, vector_store=store, llm_client=llm)
    res = svc.match_dict(
        snapshot_date="2026-12-07",
        direction="Natural language processing",
        summary=(
            "Contact me at applicant@sjtu.edu.cn or +86 13812345678. "
            "我的学号：521030910001；联系电话：021-12345678。Research on language models."
        ),
        top_k=5,
    )

    # PII must never reach embeddings or LLM prompts
    assert llm.embedded_inputs
    for secret in ("applicant@sjtu.edu.cn", "13812345678", "521030910001", "021-12345678"):
        assert secret not in llm.embedded_inputs[0]
        assert secret not in llm.last_user_prompt
    assert "<untrusted_data source=" in llm.last_user_prompt

    # Hallucinated advisor and hallucinated paper must be filtered out
    assert res["mode"] == "ai-semantic"
    assert len(res["items"]) == 1
    item = res["items"][0]
    assert item["advisor_id"] == "stanford-alice-chen"
    assert item["level"] == "related"
    assert item["evidence"] == [{"title": "Mock Language Models", "year": 2025}]


def test_build_default_services_wires_match_and_draft_lazily():
    from app.config import load_settings
    from app.services.draft_pipeline import OutreachDraftService
    from app.services.factory import build_service_bundle
    from app.services.sync_service import VectorSyncService

    cfg = load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "tok-123"})
    match_svc, draft_svc, sync_svc = build_service_bundle(cfg)
    assert isinstance(match_svc, TwoStageMatchService)
    assert isinstance(draft_svc, OutreachDraftService)
    assert isinstance(sync_svc, VectorSyncService)
    # Match service and sync service MUST share the exact same in-process VectorStore
    assert match_svc._vectors is sync_svc._store


def test_vector_sync_service_activates_semantic_matching_and_picks_up_new_snapshots():
    from app.services.sync_service import VectorSyncService

    class _DynamicSnapshotRepo:
        def __init__(self, snapshots: dict[str, list[FacultyDocument]]) -> None:
            self.snapshots = snapshots

        def resolve_snapshot_date(self, raw_date: str | None = None) -> str:
            if raw_date:
                if raw_date not in self.snapshots:
                    raise LookupError(f"snapshot not found: {raw_date}")
                return raw_date
            if not self.snapshots:
                raise LookupError("no snapshots")
            return sorted(self.snapshots.keys())[-1]

        def load_snapshot_documents(self, snapshot_date: str) -> list[FacultyDocument]:
            return list(self.snapshots.get(snapshot_date, []))

        def load_faculty_documents(self, snapshot_date: str, faculty_ids: list[str]) -> dict[str, FacultyDocument]:
            return {
                d.faculty_id: d
                for d in self.snapshots.get(snapshot_date, [])
                if d.faculty_id in faculty_ids
            }

    class _SemanticLLM:
        """Maps paraphrased concepts (with zero shared keywords) to the same vector axis."""

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            out = []
            for t in texts:
                low = t.lower()
                nlp_axis = 1.0 if any(k in low for k in ("language", "nlp", "transformer", "token pruning")) else 0.0
                sys_axis = 1.0 if any(k in low for k in ("compiler", "kernel", "gpu scheduling")) else 0.0
                out.append([nlp_axis, sys_axis])
            return out

        def complete_json(self, system_prompt: str, user_prompt: str, validator):
            if "cmu-dan-wu" in user_prompt:
                payload = {
                    "items": [
                        {
                            "advisor_id": "cmu-dan-wu",
                            "level": "related",
                            "reason": "Semantic alignment between GPU scheduling and ML compilers.",
                            "evidence": [{"title": "Tensor Graph Compilers", "year": 2026}],
                        }
                    ]
                }
            else:
                payload = {
                    "items": [
                        {
                            "advisor_id": "stanford-alice-chen",
                            "level": "related",
                            "reason": "Semantic alignment between transformer token pruning and language models.",
                            "evidence": [{"title": "Mock Language Models", "year": 2025}],
                        }
                    ]
                }
            return validator(json.dumps(payload))

    repo = _DynamicSnapshotRepo(
        {
            "2026-12-07": [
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
                )
            ]
        }
    )
    store = InMemoryVectorStore()
    llm = _SemanticLLM()
    sync_svc = VectorSyncService(repo=repo, llm_client=llm, vector_store=store)
    match_svc = TwoStageMatchService(repo=repo, vector_store=store, llm_client=llm)

    # 1. Before sync, index is empty -> semantic search finds no candidates
    pre = match_svc.match_dict(
        snapshot_date="2026-12-07",
        direction="transformer token pruning",
        summary="",
        top_k=5,
    )
    assert pre["items"] == []

    # 2. Run sync_once (same call executed by lifespan scheduler & POST /internal/v1/sync-vectors)
    s1 = sync_svc.sync_once()
    assert s1.snapshot_date == "2026-12-07"
    assert s1.upserted == 1
    assert sync_svc.status()["last_snapshot_date"] == "2026-12-07"

    # 3. Paraphrased query with ZERO shared keywords now produces grounded ai-semantic matches
    post = match_svc.match_dict(
        snapshot_date="2026-12-07",
        direction="transformer token pruning",
        summary="",
        top_k=5,
    )
    assert post["mode"] == "ai-semantic"
    assert len(post["items"]) == 1
    assert post["items"][0]["advisor_id"] == "stanford-alice-chen"
    assert post["items"][0]["evidence"] == [{"title": "Mock Language Models", "year": 2025}]

    # 4. A newer snapshot arrives in MySQL -> next scheduler tick indexes it automatically
    repo.snapshots["2026-12-14"] = [
        FacultyDocument(
            snapshot_date="2026-12-14",
            faculty_id="cmu-dan-wu",
            school_key="cmu",
            school_name_en="Carnegie Mellon University",
            name="Dan Wu",
            title="Assistant Professor",
            role_group="faculty",
            topics=("ML compilers",),
            papers=(PaperRef("conf/asplos/Wu2026", "Tensor Graph Compilers", 2026, "ASPLOS"),),
        )
    ]
    s2 = sync_svc.sync_once()
    assert s2.snapshot_date == "2026-12-14"
    assert s2.upserted == 1
    assert sync_svc.status()["last_snapshot_date"] == "2026-12-14"

    next_res = match_svc.match_dict(
        snapshot_date="2026-12-14",
        direction="GPU scheduling",
        summary="",
        top_k=5,
    )
    assert next_res["mode"] == "ai-semantic"
    assert next_res["items"][0]["advisor_id"] == "cmu-dan-wu"
