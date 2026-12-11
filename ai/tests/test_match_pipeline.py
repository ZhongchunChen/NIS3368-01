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
    from app.services.factory import build_default_services

    cfg = load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "tok-123"})
    match_svc, draft_svc = build_default_services(cfg)
    assert isinstance(match_svc, TwoStageMatchService)
    assert isinstance(draft_svc, OutreachDraftService)
