"""Template-grounded outreach email generation pipeline and SSE formatter."""

from __future__ import annotations

import json
import re
from typing import Callable, Iterator

from app.services.faculty_context import AdvisorContext, FacultyContextLoader
from app.services.llm_client import LLMClient
from app.services.outreach_prompts import (
    VALID_TEMPLATES,
    build_outreach_prompts,
    resolve_template_id,
)
from app.services.prompt_guard import sanitize_single_line_subject

_BODY_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CV_ATTACHMENT_SENTENCE_RE = re.compile(
    r"(?i)[ \t]*(?:"
    r"I(?:'|’)?(?:ve| have)\s+attached\s+my\s+(?:cv|resume|curriculum\s+vitae)"
    r"|Please\s+find\s+(?:attached\s+my|my)\s+(?:cv|resume|curriculum\s+vitae)(?:\s+attached)?"
    r"|My\s+(?:cv|resume|curriculum\s+vitae)\s+is\s+attached"
    r")[^.\n]*\.?"
)


class OutreachDraftService:
    """Generates plain-text, template-grounded outreach drafts from verified MySQL data."""

    def __init__(self, *, context_loader: FacultyContextLoader, llm_client: LLMClient) -> None:
        self._loader = context_loader
        self._llm = llm_client

    def generate_draft_dict(
        self,
        *,
        snapshot_date: str,
        advisor_id: str,
        experience: str = "",
        variant: int = 1,
        template_id: str | None = None,
        cv_attached: bool = False,
        payload_validator: Callable[[str], dict] | None = None,
    ) -> dict:
        ctx: AdvisorContext = self._loader.load(snapshot_date, advisor_id)
        chosen_template = resolve_template_id(template_id, variant)
        system_prompt, user_prompt = build_outreach_prompts(
            ctx,
            experience=experience,
            template_id=chosen_template,
            cv_attached=cv_attached,
        )

        validator = payload_validator or _default_draft_validator
        raw = self._llm.complete_json(system_prompt, user_prompt, validator)

        subject = sanitize_single_line_subject(str(raw["subject"]), max_chars=200)
        if not subject:
            subject = f"PhD inquiry — {ctx.topics[0] if ctx.topics else 'research opportunity'}"

        body = _BODY_CTRL_RE.sub("", str(raw["body"])).strip()
        if not cv_attached:
            body = _CV_ATTACHMENT_SENTENCE_RE.sub("", body).strip()

        missing_fields = _normalize_missing_fields(raw.get("missing_fields", []), ctx)

        return {
            "advisor_id": ctx.faculty_id,
            "template_id": chosen_template,
            "subject": subject,
            "body": body,
            "missing_fields": missing_fields,
            "mode": "ai-template",
        }

    def stream_draft_sse(
        self,
        *,
        snapshot_date: str,
        advisor_id: str,
        experience: str = "",
        variant: int = 1,
        template_id: str | None = None,
        cv_attached: bool = False,
        payload_validator: Callable[[str], dict] | None = None,
        chunk_size: int = 80,
    ) -> Iterator[str]:
        """Yield validated draft output formatted as Server-Sent Events frames."""
        draft = self.generate_draft_dict(
            snapshot_date=snapshot_date,
            advisor_id=advisor_id,
            experience=experience,
            variant=variant,
            template_id=template_id,
            cv_attached=cv_attached,
            payload_validator=payload_validator,
        )
        meta = {
            "advisor_id": draft["advisor_id"],
            "template_id": draft["template_id"],
            "subject": draft["subject"],
            "missing_fields": draft["missing_fields"],
            "mode": draft["mode"],
        }
        yield f"event: meta\ndata: {json.dumps(meta, ensure_ascii=False)}\n\n"

        body = draft["body"]
        step = max(1, chunk_size)
        for idx in range(0, len(body), step):
            chunk = {"delta": body[idx : idx + step]}
            yield f"event: chunk\ndata: {json.dumps(chunk, ensure_ascii=False)}\n\n"

        yield f"event: done\ndata: {json.dumps(draft, ensure_ascii=False)}\n\n"


def _default_draft_validator(raw_json: str) -> dict:
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("draft response must be a JSON object")
    if data.get("template_id") not in VALID_TEMPLATES:
        raise ValueError("invalid template_id in draft response")
    if not isinstance(data.get("subject"), str) or not data["subject"].strip():
        raise ValueError("subject must be a non-empty string")
    if not isinstance(data.get("body"), str) or not data["body"].strip():
        raise ValueError("body must be a non-empty string")
    missing = data.get("missing_fields", [])
    if not isinstance(missing, list) or any(not isinstance(x, str) for x in missing):
        raise ValueError("missing_fields must be a list of strings")
    return data


def _normalize_missing_fields(raw_missing: list[str], ctx: AdvisorContext) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []

    def _add(field: str) -> None:
        cleaned = field.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)

    if ctx.verified_salutation_title is None:
        _add("advisor_title")
    if not ctx.surname:
        _add("advisor_surname")
    for item in raw_missing:
        _add(item)
    return out
