"""Factory building default lazy-initialized AI services for normal startup."""

from __future__ import annotations

from app.config import Settings
from app.services.draft_pipeline import OutreachDraftService
from app.services.faculty_context import FacultyContextLoader
from app.services.faculty_repo import MySQLFacultyRepository
from app.services.llm_client import OpenAICompatibleLLMClient
from app.services.match_pipeline import TwoStageMatchService
from app.services.vector_store import ChromaVectorStore


def build_default_services(cfg: Settings) -> tuple[TwoStageMatchService, OutreachDraftService]:
    """Instantiate lazy-initialized production match and draft services from Settings."""
    repo = MySQLFacultyRepository(cfg)
    llm_client = OpenAICompatibleLLMClient(cfg)
    vector_store = ChromaVectorStore(cfg.chroma_persist_dir)
    match_svc = TwoStageMatchService(repo=repo, vector_store=vector_store, llm_client=llm_client)
    draft_svc = OutreachDraftService(context_loader=FacultyContextLoader(repo), llm_client=llm_client)
    return match_svc, draft_svc
