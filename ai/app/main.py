"""FastAPI entrypoint for the internal Jiaoliu AI microservice."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.config import Settings, load_settings
from app.middleware.internal_auth import InternalAuthMiddleware, REQUEST_ID_HEADER
from app.routers.drafts import router as drafts_router
from app.routers.match import router as match_router
from app.services.draft_pipeline import OutreachDraftService
from app.services.factory import build_default_services
from app.services.match_pipeline import TwoStageMatchService


def create_app(
    settings: Settings | None = None,
    *,
    match_service: TwoStageMatchService | None = None,
    draft_service: OutreachDraftService | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    tz = ZoneInfo(cfg.timezone)

    if match_service is None or draft_service is None:
        default_match, default_draft = build_default_services(cfg)
        if match_service is None:
            match_service = default_match
        if draft_service is None:
            draft_service = default_draft

    app = FastAPI(
        title="Jiaoliu Internal AI Service",
        version="0.1.0",
        docs_url=None if cfg.app_env == "production" else "/docs",
        redoc_url=None,
    )
    app.state.settings = cfg
    app.state.match_service = match_service
    app.state.draft_service = draft_service

    app.add_middleware(InternalAuthMiddleware, internal_token=cfg.internal_api_token)
    app.include_router(match_router)
    app.include_router(drafts_router)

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
        return {
            "data": {
                "status": "ok",
                "service": "jiaoliu-ai",
                "time": datetime.now(tz).isoformat(timespec="seconds"),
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
