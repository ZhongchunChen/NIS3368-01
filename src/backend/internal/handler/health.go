package handler

import (
	"context"
	"net/http"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// CheckFunc checks the health of a single backing dependency (e.g., MySQL, Redis).
type CheckFunc func(ctx context.Context) error

// SnapshotDateFunc returns the latest available snapshot date (YYYY-MM-DD),
// or an empty string if none has been loaded yet.
type SnapshotDateFunc func(ctx context.Context) (string, error)

// HealthHandler serves liveness (/healthz), readiness (/readyz), and
// frontend-compatible API health (/api/v1/health).
type HealthHandler struct {
	loc          *time.Location
	checks       map[string]CheckFunc
	snapshotDate SnapshotDateFunc
	mode         string
	checkTimeout time.Duration
}

// NewHealthHandler constructs a HealthHandler with optional dependency checks
// and snapshot resolver.
func NewHealthHandler(loc *time.Location, checks map[string]CheckFunc, snapshotDate SnapshotDateFunc) *HealthHandler {
	if loc == nil {
		loc = time.UTC
	}
	copied := make(map[string]CheckFunc, len(checks))
	for name, fn := range checks {
		if fn != nil {
			copied[name] = fn
		}
	}
	return &HealthHandler{
		loc:          loc,
		checks:       copied,
		snapshotDate: snapshotDate,
		mode:         "faculty-snapshot",
		checkTimeout: 2 * time.Second,
	}
}

// Healthz reports process liveness for container orchestrators.
func (h *HealthHandler) Healthz(c *gin.Context) {
	response.OK(c, gin.H{
		"status": "ok",
		"time":   time.Now().In(h.loc).Format(time.RFC3339),
	})
}

// APIHealth serves GET /api/v1/health matching docs/frontend/api.md (F04).
func (h *HealthHandler) APIHealth(c *gin.Context) {
	var snap any = nil
	if h.snapshotDate != nil {
		ctx, cancel := context.WithTimeout(c.Request.Context(), h.checkTimeout)
		dateStr, err := h.snapshotDate(ctx)
		cancel()
		if err == nil && dateStr != "" {
			snap = dateStr
		}
	}

	response.OK(c, gin.H{
		"status":       "ok",
		"mode":         h.mode,
		"snapshotDate": snap,
	})
}

// Readyz verifies registered backing dependencies and reports readiness.
func (h *HealthHandler) Readyz(c *gin.Context) {
	results := make(map[string]string, len(h.checks))
	ready := true

	for name, checkFn := range h.checks {
		ctx, cancel := context.WithTimeout(c.Request.Context(), h.checkTimeout)
		err := checkFn(ctx)
		cancel()

		if err != nil {
			results[name] = "unavailable"
			ready = false
		} else {
			results[name] = "ok"
		}
	}

	payload := gin.H{
		"status": "ready",
		"checks": results,
		"time":   time.Now().In(h.loc).Format(time.RFC3339),
	}

	if !ready {
		payload["status"] = "not_ready"
		response.ErrorWithDetails(
			c,
			http.StatusServiceUnavailable,
			response.CodeServiceUnavailable,
			"service dependencies unavailable",
			payload,
		)
		return
	}

	response.OK(c, payload)
}
