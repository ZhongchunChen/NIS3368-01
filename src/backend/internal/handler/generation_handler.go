package handler

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/gin-gonic/gin"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

const (
	maxDirectionRunes  = 200
	maxSummaryRunes    = 4000
	maxExperienceRunes = 4000
)

// QuotaTierLookup resolves an authenticated user's authoritative AI quota tier.
type QuotaTierLookup interface {
	GetProfile(ctx context.Context, publicID string) (service.UserProfileDTO, error)
}

// GenerationHandler serves POST /api/v1/matches and POST /api/v1/drafts
// enforcing SR-01 (strict field allowlist, no extra contact/attachment fields),
// SR-02 (Content-Type, 16 KiB limit, text lengths), optional daily AI quota,
// and docs/frontend/api.md.
type GenerationHandler struct {
	Releases         ReleaseSource
	matches          *service.MatchService
	drafts           *service.DraftService
	quota            *service.QuotaService
	tierLookup       QuotaTierLookup
	log              *zap.Logger
	maxJSONBodyBytes int64
}

func NewGenerationHandler(matches *service.MatchService, drafts *service.DraftService, maxJSONBodyBytes int64) *GenerationHandler {
	return &GenerationHandler{
		matches:          matches,
		drafts:           drafts,
		maxJSONBodyBytes: maxJSONBodyBytes,
	}
}

// WithQuotaService enables per-user daily AI quota enforcement and automatic
// refund when an AI call fails or falls back to local deterministic mode.
func (h *GenerationHandler) WithQuotaService(quota *service.QuotaService, tierLookup QuotaTierLookup, log *zap.Logger) *GenerationHandler {
	h.quota = quota
	h.tierLookup = tierLookup
	h.log = log
	return h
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

	consumed, hasConsumed, skipAI, aborted := h.acquireAIQuota(c, h.matches.HasAI())
	if aborted {
		return
	}

	res, err := h.matches.MatchProfile(c.Request.Context(), service.MatchInput{
		Direction: direction,
		Summary:   summary,
		RequestID: response.RequestID(c),
		SkipAI:    skipAI,
	})
	if err != nil {
		h.finishAIQuota(c, consumed, hasConsumed, false)
		if errors.Is(err, service.ErrEmptyProfile) {
			response.BadRequest(c, response.CodeEmptyProfile, "please provide a research direction or project summary")
			return
		}
		handleSnapshotOrLookupError(c, err)
		return
	}
	h.finishAIQuota(c, consumed, hasConsumed, res.Mode == service.MatchModeAISemantic)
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

	var date, title string
	var published *model.AdvisorDTO
	release := c.GetHeader("X-Release-ID")
	if release != "" {
		if h.Releases == nil {
			response.ServiceUnavailable(c, "release unavailable")
			return
		}
		cat, err := h.Releases.Load(c.Request.Context())
		if err != nil {
			response.ServiceUnavailable(c, "release unavailable")
			return
		}
		e := cat.ByID["cs__"+advisorID]
		if cat.ID != release || e == nil {
			response.Conflict(c, "release changed")
			return
		}
		date, title, published = cat.WindowFor("cs").Date, e.Title, &e.Advisor
	}
	h.generateDraft(c, service.DraftInput{
		AdvisorID: advisorID, SnapshotDate: date, Published: published, OfficialTitle: title, Release: release,
		Experience: experience, Variant: variant,
	}, "")
}

// Legacy CS requests and versioned appointments use a single charge/refund path.
func (h *GenerationHandler) generateDraft(c *gin.Context, input service.DraftInput, appointment string) {
	consumed, hasConsumed, skipAI, aborted := h.acquireAIQuota(c, h.drafts.HasAI())
	if aborted {
		return
	}
	input.RequestID = response.RequestID(c)
	input.SkipAI = skipAI
	res, err := h.drafts.CreateDraft(c.Request.Context(), input)
	if err != nil {
		h.finishAIQuota(c, consumed, hasConsumed, false)
		handleAdvisorError(c, err)
		return
	}
	h.finishAIQuota(c, consumed, hasConsumed, res.Mode == service.DraftModeAITemplate)
	if appointment != "" {
		res.AdvisorID = appointment
	}
	response.OK(c, res)
}

func (h *GenerationHandler) acquireAIQuota(c *gin.Context, aiEnabled bool) (service.QuotaStatus, bool, bool, bool) {
	if !aiEnabled || h.quota == nil {
		return service.QuotaStatus{}, false, false, false
	}

	subjectKey := ""
	tier := model.AIQuotaTierBasic
	if user, ok := middleware.GetAuthUser(c); ok {
		subjectKey = user.PublicID
		if h.tierLookup != nil {
			profile, err := h.tierLookup.GetProfile(c.Request.Context(), user.PublicID)
			if err != nil {
				if h.log != nil {
					h.log.Warn("failed to resolve user quota tier, degrading to local non-AI fallback",
						zap.String("request_id", response.RequestID(c)),
						zap.String("public_id", user.PublicID),
						zap.Error(err),
					)
				}
				return service.QuotaStatus{}, false, true, false
			}
			if profile.AIQuotaTier > 0 {
				tier = profile.AIQuotaTier
			}
		}
	} else {
		// Enforce basic daily AI quota keyed by client IP for anonymous browser callers
		// so unauthenticated requests cannot bypass daily AI usage limits.
		clientIP := c.ClientIP()
		if clientIP == "" {
			clientIP = "unknown"
		}
		subjectKey = "anon:" + clientIP
	}

	status, err := h.quota.Consume(c.Request.Context(), subjectKey, tier)
	if errors.Is(err, service.ErrQuotaExceeded) {
		setQuotaHeaders(c, status)
		response.TooManyRequests(c, "daily AI quota exceeded")
		return service.QuotaStatus{}, false, false, true
	}
	if err != nil {
		if h.log != nil {
			h.log.Warn("quota check unavailable, degrading to local non-AI fallback",
				zap.String("request_id", response.RequestID(c)),

				zap.Error(err),
			)
		}
		return service.QuotaStatus{}, false, true, false
	}
	return status, true, false, false
}

func (h *GenerationHandler) finishAIQuota(c *gin.Context, consumed service.QuotaStatus, hasConsumed bool, usedAI bool) {
	if !hasConsumed || h.quota == nil {
		return
	}
	if !usedAI {
		ctx, cancel := context.WithTimeout(context.WithoutCancel(c.Request.Context()), 3*time.Second)
		defer cancel()
		if err := h.quota.Refund(ctx, consumed); err != nil && h.log != nil {
			h.log.Warn("failed to refund unused AI quota unit",
				zap.String("request_id", response.RequestID(c)),
				zap.Error(err),
			)
		}
		return
	}
	setQuotaHeaders(c, consumed)
}

func setQuotaHeaders(c *gin.Context, status service.QuotaStatus) {
	c.Header("X-Quota-Limit", strconv.Itoa(status.Limit))
	c.Header("X-Quota-Remaining", strconv.Itoa(status.Remaining))
	if status.ResetAt != "" {
		c.Header("X-Quota-Reset", status.ResetAt)
	}
}
