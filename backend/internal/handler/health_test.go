package handler

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

func TestHealthz(t *testing.T) {
	gin.SetMode(gin.TestMode)
	loc, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatalf("load location: %v", err)
	}

	h := NewHealthHandler(loc, nil, nil)
	r := gin.New()
	r.Use(middleware.RequestID())
	r.GET("/healthz", h.Healthz)

	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/healthz", nil))

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200", rec.Code)
	}
	reqID := rec.Header().Get(response.RequestIDHeader)
	if reqID == "" {
		t.Fatalf("expected X-Request-ID header on /healthz")
	}

	var body struct {
		RequestID string `json:"request_id"`
		Data      struct {
			Status string `json:"status"`
			Time   string `json:"time"`
		} `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("unmarshal /healthz: %v", err)
	}
	if body.Data.Status != "ok" {
		t.Errorf("unexpected /healthz body: %+v", body)
	}
	if body.RequestID != reqID {
		t.Errorf("body request_id = %q, header = %q", body.RequestID, reqID)
	}
	if !strings.HasSuffix(body.Data.Time, "+08:00") {
		t.Errorf("time = %q, expected Asia/Shanghai +08:00 offset", body.Data.Time)
	}
}

func TestAPIHealth(t *testing.T) {
	gin.SetMode(gin.TestMode)

	t.Run("returns snapshotDate when resolver succeeds", func(t *testing.T) {
		h := NewHealthHandler(time.UTC, nil, func(ctx context.Context) (string, error) {
			return "2026-12-07", nil
		})
		r := gin.New()
		r.Use(middleware.RequestID())
		r.GET("/api/v1/health", h.APIHealth)

		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/health", nil))

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		var body struct {
			Data struct {
				Status       string  `json:"status"`
				Mode         string  `json:"mode"`
				SnapshotDate *string `json:"snapshotDate"`
			} `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if body.Data.Status != "ok" || body.Data.Mode != "faculty-snapshot" {
			t.Errorf("unexpected data: %+v", body.Data)
		}
		if body.Data.SnapshotDate == nil || *body.Data.SnapshotDate != "2026-12-07" {
			t.Errorf("snapshotDate = %v, want 2026-12-07", body.Data.SnapshotDate)
		}
	})

	t.Run("returns null snapshotDate when no resolver wired yet", func(t *testing.T) {
		h := NewHealthHandler(time.UTC, nil, nil)
		r := gin.New()
		r.GET("/api/v1/health", h.APIHealth)

		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/health", nil))

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		if !strings.Contains(rec.Body.String(), `"snapshotDate":null`) {
			t.Errorf("expected null snapshotDate, got %s", rec.Body.String())
		}
	})
}

func TestReadyz_AllHealthy(t *testing.T) {
	gin.SetMode(gin.TestMode)
	h := NewHealthHandler(time.UTC, map[string]CheckFunc{
		"mysql": func(ctx context.Context) error { return nil },
		"redis": func(ctx context.Context) error { return nil },
	}, nil)

	r := gin.New()
	r.Use(middleware.RequestID())
	r.GET("/readyz", h.Readyz)

	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/readyz", nil))

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200", rec.Code)
	}

	var body struct {
		Data struct {
			Status string            `json:"status"`
			Checks map[string]string `json:"checks"`
		} `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("unmarshal /readyz: %v", err)
	}
	if body.Data.Status != "ready" {
		t.Errorf("unexpected /readyz body: %+v", body)
	}
	if body.Data.Checks["mysql"] != "ok" || body.Data.Checks["redis"] != "ok" {
		t.Errorf("checks = %+v, want mysql=ok redis=ok", body.Data.Checks)
	}
}

func TestReadyz_DependencyUnavailable(t *testing.T) {
	gin.SetMode(gin.TestMode)
	h := NewHealthHandler(time.UTC, map[string]CheckFunc{
		"mysql": func(ctx context.Context) error { return nil },
		"redis": func(ctx context.Context) error { return errors.New("dial tcp 127.0.0.1:6379: password=secret") },
	}, nil)

	r := gin.New()
	r.Use(middleware.RequestID())
	r.GET("/readyz", h.Readyz)

	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/readyz", nil))

	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("status = %d, want 503", rec.Code)
	}
	if strings.Contains(rec.Body.String(), "password=secret") {
		t.Fatalf("raw dependency error leaked into /readyz response: %s", rec.Body.String())
	}

	var body struct {
		Error struct {
			Code    string `json:"code"`
			Message string `json:"message"`
			Details struct {
				Status string            `json:"status"`
				Checks map[string]string `json:"checks"`
			} `json:"details"`
		} `json:"error"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("unmarshal /readyz: %v", err)
	}
	if body.Error.Code != response.CodeServiceUnavailable || body.Error.Details.Status != "not_ready" {
		t.Errorf("unexpected /readyz error body: %+v", body)
	}
	if body.Error.Details.Checks["mysql"] != "ok" || body.Error.Details.Checks["redis"] != "unavailable" {
		t.Errorf("checks = %+v, want mysql=ok redis=unavailable", body.Error.Details.Checks)
	}
}
