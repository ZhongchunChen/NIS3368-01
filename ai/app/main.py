"""FastAPI entrypoint for the internal Jiaoliu AI microservice."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import logging
import os
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.config import Settings, load_settings
from app.routers.retrieval import router as retrieval_router
from app.routers.release_drafts import router as release_draft_router
from app.middleware.internal_auth import InternalAuthMiddleware, REQUEST_ID_HEADER
from app.routers.drafts import router as drafts_router
from app.routers.match import router as match_router
from app.routers.sync import publisher, router as sync_router
from app.services.draft_pipeline import OutreachDraftService
from app.services.factory import build_service_bundle
from app.services.match_pipeline import TwoStageMatchService
from app.services.sync_service import VectorSyncService

logger = logging.getLogger("jiaoliu.ai")


async def _vector_sync_loop(sync_service: VectorSyncService, interval_seconds: int) -> None:
    """Periodically sync the latest MySQL snapshot into the live ChromaVectorStore."""
    while True:
        try:
            summary = await asyncio.to_thread(sync_service.sync_once, None)
            logger.info(
                "vector sync complete snapshot=%s total=%d upserted=%d skipped=%d deleted=%d",
                summary.snapshot_date,
                summary.total_faculty,
                summary.upserted,
                summary.skipped_unchanged,
                summary.deleted,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("vector sync deferred/failed (will retry in %ds): %s", interval_seconds, type(exc).__name__)
        await asyncio.sleep(interval_seconds)


def create_app(
    settings: Settings | None = None,
    *,
    match_service: TwoStageMatchService | None = None,
    draft_service: OutreachDraftService | None = None,
    sync_service: VectorSyncService | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    tz = ZoneInfo(cfg.timezone)
    token = os.getenv("V2_PUBLISH_TOKEN", "")
    if token and (len(token) < 32 or token == cfg.internal_api_token or not token.isascii()
                  or not token.isprintable() or token.strip() != token):
        raise ValueError("V2_PUBLISH_TOKEN must be a dedicated printable ASCII secret of at least 32 characters")
    if token and int(os.getenv("V2_EMBED_DAILY_DOCUMENTS", "0")) < 0:
        raise ValueError("V2_EMBED_DAILY_DOCUMENTS must be non-negative")

    if match_service is None or draft_service is None or sync_service is None:
        default_match, default_draft, default_sync = build_service_bundle(cfg)
        if match_service is None:
            match_service = default_match
        if draft_service is None:
            draft_service = default_draft
        if sync_service is None:
            sync_service = default_sync

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        sync_task: asyncio.Task | None = None
        if cfg.vector_sync_enabled and not token and application.state.sync_service is not None:
            sync_task = asyncio.create_task(
                _vector_sync_loop(application.state.sync_service, cfg.vector_sync_interval_seconds)
            )
        try:
            yield
        finally:
            if sync_task is not None:
                sync_task.cancel()
                try:
                    await sync_task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="Jiaoliu Internal AI Service",
        version="0.1.0",
        docs_url=None if cfg.app_env == "production" else "/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.match_service = match_service
    app.state.draft_service = draft_service
    app.state.sync_service = sync_service

    app.add_middleware(InternalAuthMiddleware, internal_token=cfg.internal_api_token)
    app.include_router(match_router)
    app.include_router(retrieval_router)
    app.include_router(release_draft_router)
    app.include_router(drafts_router)
    app.include_router(sync_router)
    app.include_router(publisher)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "")
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "code": "invalid_body",
                    "message": "request payload does not satisfy the internal API schema",
                },
                "request_id": request_id,
            },
            headers={
                REQUEST_ID_HEADER: request_id,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/healthz")
    async def healthz(request: Request) -> dict:
        sync_svc: VectorSyncService | None = getattr(request.app.state, "sync_service", None)
        return {
            "data": {
                "status": "ok",
                "service": "jiaoliu-ai",
                "time": datetime.now(tz).isoformat(timespec="seconds"),
                "embedding_configured": cfg.embedding_configured,
                "vector_sync": sync_svc.status() if sync_svc is not None else None,
            },
            "request_id": getattr(request.state, "request_id", ""),
        }

    @app.get("/internal/v1/ping")
    async def internal_ping(request: Request) -> dict:
        return {
            "data": {
                "status": "ok",
                "authenticated": True,
            },
            "request_id": getattr(request.state, "request_id", ""),
        }

    return app


app = create_app()
