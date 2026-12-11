"""POST /internal/v1/drafts and optional POST /internal/v1/drafts/stream routers."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.schemas import DraftRequest, DraftResponse
from app.services.draft_pipeline import OutreachDraftService
from app.services.faculty_context import AdvisorNotFoundError
from app.services.llm_client import LLMOutputValidationError, LLMUpstreamError

router = APIRouter(prefix="/internal/v1", tags=["drafts"])


@router.post("/drafts")
async def create_draft(payload: DraftRequest, request: Request):
    request_id = getattr(request.state, "request_id", "")
    draft_service: OutreachDraftService | None = getattr(request.app.state, "draft_service", None)
    if draft_service is None:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": "draft generation service is not configured"},
                "request_id": request_id,
            },
        )

    try:
        result = draft_service.generate_draft_dict(
            snapshot_date=payload.snapshot_date,
            advisor_id=payload.advisor_id,
            experience=payload.experience,
            variant=payload.variant,
            template_id=payload.template_id,
            cv_attached=payload.cv_attached,
        )
        validated = DraftResponse.model_validate(result)
    except AdvisorNotFoundError:
        return JSONResponse(
            status_code=404,
            content={
                "error": {"code": "advisor_not_found", "message": "advisor not found in snapshot"},
                "request_id": request_id,
            },
        )
    except LLMOutputValidationError:
        return JSONResponse(
            status_code=502,
            content={
                "error": {"code": "invalid_llm_output", "message": "LLM returned malformed draft output"},
                "request_id": request_id,
            },
        )
    except LLMUpstreamError:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": "upstream LLM service unavailable"},
                "request_id": request_id,
            },
        )

    return {
        "data": validated.model_dump(),
        "request_id": request_id,
    }


@router.post("/drafts/stream")
async def stream_draft(payload: DraftRequest, request: Request):
    """Optional SSE streaming endpoint for future frontend streaming adoption."""
    request_id = getattr(request.state, "request_id", "")
    draft_service: OutreachDraftService | None = getattr(request.app.state, "draft_service", None)
    if draft_service is None:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": "draft generation service is not configured"},
                "request_id": request_id,
            },
        )

    try:
        frames = list(
            draft_service.stream_draft_sse(
                snapshot_date=payload.snapshot_date,
                advisor_id=payload.advisor_id,
                experience=payload.experience,
                variant=payload.variant,
                template_id=payload.template_id,
                cv_attached=payload.cv_attached,
            )
        )
    except AdvisorNotFoundError:
        return JSONResponse(
            status_code=404,
            content={
                "error": {"code": "advisor_not_found", "message": "advisor not found in snapshot"},
                "request_id": request_id,
            },
        )
    except LLMOutputValidationError:
        return JSONResponse(
            status_code=502,
            content={
                "error": {"code": "invalid_llm_output", "message": "LLM returned malformed draft output"},
                "request_id": request_id,
            },
        )
    except LLMUpstreamError:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": "upstream LLM service unavailable"},
                "request_id": request_id,
            },
        )

    return StreamingResponse(
        iter(frames),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Request-ID": request_id,
        },
    )
