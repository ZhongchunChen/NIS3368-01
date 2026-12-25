"""Factory building default lazy-initialized AI services sharing one VectorStore."""

from __future__ import annotations

from app.config import Settings
from app.services.draft_pipeline import OutreachDraftService
from app.services.faculty_context import FacultyContextLoader
from app.services.faculty_repo import MySQLFacultyRepository
from app.services.llm_client import OpenAICompatibleLLMClient
from app.services.match_pipeline import TwoStageMatchService
from app.services.sync_service import VectorSyncService
from app.services.vector_store import ChromaVectorStore


def build_service_bundle(
    cfg: Settings,
) -> tuple[TwoStageMatchService, OutreachDraftService, VectorSyncService]:
    """Instantiate production match, draft, and vector-sync services sharing one VectorStore."""
    repo = MySQLFacultyRepository(cfg)
    llm_client = OpenAICompatibleLLMClient(cfg)
    vector_store = ChromaVectorStore(cfg.chroma_persist_dir)
    match_svc = TwoStageMatchService(repo=repo, vector_store=vector_store, llm_client=llm_client)
    draft_svc = OutreachDraftService(context_loader=FacultyContextLoader(repo), llm_client=llm_client)
    sync_svc = VectorSyncService(
        repo=repo,
        settings=cfg,
        llm_client=OpenAICompatibleLLMClient(cfg, max_retries=0),
        vector_store=vector_store,
        batch_size=cfg.vector_sync_batch_size,
        timezone=cfg.timezone,
    )
    return match_svc, draft_svc, sync_svc


def build_default_services(cfg: Settings) -> tuple[TwoStageMatchService, OutreachDraftService]:
    """Backward-compatible wrapper returning default match and draft services."""
    match_svc, draft_svc, _ = build_service_bundle(cfg)
    return match_svc, draft_svc
