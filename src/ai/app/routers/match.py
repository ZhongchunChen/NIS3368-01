"""POST /internal/v1/match router."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.schemas import MatchRequest, MatchResponse
from app.services.llm_client import LLMOutputValidationError, LLMUpstreamError
from app.services.match_pipeline import TwoStageMatchService

router = APIRouter(prefix="/internal/v1", tags=["match"])


def _validate_match_response(raw_json: str) -> dict:
    validated = MatchResponse.model_validate_json(raw_json)
    return validated.model_dump()


@router.post("/match")
async def match_advisors(payload: MatchRequest, request: Request):
    request_id = getattr(request.state, "request_id", "")
    match_service: TwoStageMatchService | None = getattr(request.app.state, "match_service", None)
    if match_service is None:
        return JSONResponse(
            status_code=503,
            content={
                "error": {"code": "service_unavailable", "message": "semantic match service is not configured"},
                "request_id": request_id,
            },
        )

    try:
        result = match_service.match_dict(
            snapshot_date=payload.snapshot_date,
            direction=payload.direction,
            summary=payload.summary,
            top_k=payload.top_k,
            payload_validator=_validate_match_response,
        )
        response_model = MatchResponse.model_validate(result)
    except LLMOutputValidationError:
        return JSONResponse(
            status_code=502,
            content={
                "error": {"code": "invalid_llm_output", "message": "LLM returned malformed match output"},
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
        "data": response_model.model_dump(),
        "request_id": request_id,
    }
