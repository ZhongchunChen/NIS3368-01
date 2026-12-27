"""Strict Pydantic v2 schemas shared across internal AI endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    """Base schema rejecting unknown fields (`extra='forbid'`)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MatchRequest(StrictModel):
    snapshot_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    direction: str = Field(default="", max_length=200)
    summary: str = Field(default="", max_length=4000)
    top_k: int = Field(default=5, ge=1, le=30)

    @model_validator(mode="after")
    def require_direction_or_summary(self) -> "MatchRequest":
        if not self.direction and not self.summary:
            raise ValueError("direction or summary is required")
        return self


class MatchEvidenceItem(StrictModel):
    title: str = Field(..., min_length=1, max_length=512)
    year: int = Field(..., ge=1950, le=2100)


class MatchCandidateItem(StrictModel):
    advisor_id: str = Field(..., pattern=r"^[a-z0-9_-]{1,64}$")
    level: Literal["related", "limited"]
    reason: str = Field(..., min_length=1, max_length=1000)
    evidence: list[MatchEvidenceItem] = Field(default_factory=list, max_length=5)


class MatchResponse(StrictModel):
    items: list[MatchCandidateItem] = Field(default_factory=list)
    mode: str = Field(default="ai-semantic")


class DraftRequest(StrictModel):
    snapshot_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    advisor_id: str = Field(..., pattern=r"^[a-z0-9_-]{1,64}$")
    experience: str = Field(default="", max_length=4000)
    variant: Literal[1, 2] = 1
    template_id: Literal["first_contact", "advertised_project", "exploratory_fit"] | None = None
    cv_attached: bool = False


class DraftResponse(StrictModel):
    advisor_id: str = Field(..., pattern=r"^[a-z0-9_-]{1,64}$")
    template_id: Literal["first_contact", "advertised_project", "exploratory_fit"]
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=10000)
    missing_fields: list[str] = Field(default_factory=list)
    mode: str = Field(default="ai-template")


class SyncVectorsRequest(StrictModel):
    snapshot_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class SyncVectorsResponse(StrictModel):
    # Full sync can report a content-addressed snapshot or a disabled worker.
    # The optional request selector remains a CS calendar date.
    snapshot_date: str = Field(..., pattern=r"^(?:\d{4}-\d{2}-\d{2}|[0-9a-f]{64}|disabled)$")
    total_faculty: int = Field(..., ge=0)
    upserted: int = Field(..., ge=0)
    skipped_unchanged: int = Field(..., ge=0)
    deleted: int = Field(..., ge=0)


class ReleasedWork(StrictModel):
    title: str = Field(min_length=1, max_length=2000)
    year: int = Field(ge=1900, le=2200)
    kind: Literal["legacy", "published", "preprint"]


class ReleaseProfile(StrictModel):
    release: str = Field(pattern=r"^[a-f0-9]{32}$")
    name: str = Field(min_length=1, max_length=255)
    title: str = Field(max_length=512)
    school: str = Field(min_length=1, max_length=255)
    research: str = Field(max_length=2400)
    works: list[ReleasedWork] = Field(max_length=5)


class ReleasedDraft(DraftRequest):
    profile: ReleaseProfile
