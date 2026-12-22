"""Generate only from the immutable evidence passed by the authenticated backend."""

from dataclasses import replace

from fastapi import APIRouter, HTTPException, Request

from app.schemas import DraftResponse, ReleasedDraft
from app.services.draft_pipeline import OutreachDraftService
from app.services.faculty_context import AdvisorContext, extract_surname, extract_verified_salutation_title
from app.services.faculty_repo import PaperRef
from app.services.llm_client import LLMOutputValidationError, LLMUpstreamError, OpenAICompatibleLLMClient
from app.services.outreach_prompts import resolve_template_id

router = APIRouter(prefix="/internal/v2")


@router.post("/drafts")
def released_draft(payload: ReleasedDraft, request: Request):
    p = payload.profile
    ctx = AdvisorContext(
        snapshot_date=payload.snapshot_date, faculty_id=payload.advisor_id, name=p.name,
        surname=extract_surname(p.name), official_title=p.title,
        verified_salutation_title=extract_verified_salutation_title(p.title),
        school_name_en=p.school, topics=(), statements=(p.research,),
        papers=tuple(PaperRef("", w.title, w.year, "", w.kind) for w in p.works),
    )
    cfg = request.app.state.settings
    client = OpenAICompatibleLLMClient(replace(cfg, llm_timeout_seconds=min(cfg.llm_timeout_seconds, 7)),
                                       max_retries=0)
    service = OutreachDraftService(context_loader=None, llm_client=client)
    try:
        result = service.generate_from_context(
            ctx, experience=payload.experience, chosen_template=resolve_template_id(None, payload.variant),
            cv_attached=False, payload_validator=None,
        )
        return {"data": DraftResponse.model_validate(result).model_dump()}
    except (LLMOutputValidationError, LLMUpstreamError, ValueError):
        raise HTTPException(503, "draft unavailable") from None
