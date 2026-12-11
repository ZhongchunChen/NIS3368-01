package handler

import (
	"errors"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

const (
	maxDirectionRunes  = 200
	maxSummaryRunes    = 4000
	maxExperienceRunes = 4000
)

// GenerationHandler serves POST /api/v1/matches and POST /api/v1/drafts
// enforcing SR-01 (strict field allowlist, no extra contact/attachment fields),
// SR-02 (Content-Type, 16 KiB limit, text lengths), and docs/frontend/api.md.
type GenerationHandler struct {
	matches          *service.MatchService
	drafts           *service.DraftService
	maxJSONBodyBytes int64
}

func NewGenerationHandler(matches *service.MatchService, drafts *service.DraftService, maxJSONBodyBytes int64) *GenerationHandler {
	return &GenerationHandler{
		matches:          matches,
		drafts:           drafts,
		maxJSONBodyBytes: maxJSONBodyBytes,
	}
}

type matchRequest struct {
	Direction *string `json:"direction"`
	Summary   *string `json:"summary"`
}

type draftRequest struct {
	AdvisorID  *string `json:"advisorId"`
	Experience *string `json:"experience"`
	Variant    *int    `json:"variant"`
}

// Match serves POST /api/v1/matches.
func (h *GenerationHandler) Match(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}

	var req matchRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}

	var rawDirection, rawSummary string
	if req.Direction != nil {
		rawDirection = *req.Direction
	}
	if req.Summary != nil {
		rawSummary = *req.Summary
	}

	direction, ok := ValidateText(c, rawDirection, "direction", maxDirectionRunes, true)
	if !ok {
		return
	}
	summary, ok := ValidateText(c, rawSummary, "summary", maxSummaryRunes, false)
	if !ok {
		return
	}
	if direction == "" && summary == "" {
		response.BadRequest(c, response.CodeEmptyProfile, "please provide a research direction or project summary")
		return
	}

	res, err := h.matches.MatchProfile(c.Request.Context(), service.MatchInput{
		Direction: direction,
		Summary:   summary,
	})
	if err != nil {
		if errors.Is(err, service.ErrEmptyProfile) {
			response.BadRequest(c, response.CodeEmptyProfile, "please provide a research direction or project summary")
			return
		}
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, res)
}

// CreateDraft serves POST /api/v1/drafts.
func (h *GenerationHandler) CreateDraft(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}

	var req draftRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}

	if req.AdvisorID == nil {
		response.BadRequest(c, response.CodeInvalidField, "advisorId is required")
		return
	}
	advisorID, ok := ValidateText(c, *req.AdvisorID, "advisorId", 64, true)
	if !ok {
		return
	}
	if !IsValidSlug(advisorID) {
		response.BadRequest(c, response.CodeInvalidField, "invalid advisorId")
		return
	}

	var rawExperience string
	if req.Experience != nil {
		rawExperience = *req.Experience
	}
	experience, ok := ValidateText(c, rawExperience, "experience", maxExperienceRunes, false)
	if !ok {
		return
	}

	variant := 1
	if req.Variant != nil {
		variant = *req.Variant
	}
	if variant != 1 && variant != 2 {
		response.BadRequest(c, response.CodeInvalidField, "variant must be 1 or 2")
		return
	}

	res, err := h.drafts.CreateDraft(c.Request.Context(), service.DraftInput{
		AdvisorID:  advisorID,
		Experience: experience,
		Variant:    variant,
	})
	if err != nil {
		handleAdvisorError(c, err)
		return
	}
	response.OK(c, res)
}
