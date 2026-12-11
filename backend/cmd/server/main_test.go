package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

func TestRouter_HealthSecurityAndErrors(t *testing.T) {
	cfg, err := config.LoadFromEnv(func(key string) (string, bool) {
		if key == "APP_ENV" {
			return "test", true
		}
		return "", false
	})
	if err != nil {
		t.Fatalf("LoadFromEnv: %v", err)
	}

	r := newRouter(cfg, zap.NewNop(), RouterDeps{})

	newLocalReq := func(method, target string) *http.Request {
		req := httptest.NewRequest(method, target, nil)
		req.Host = "127.0.0.1:8080"
		return req
	}

	t.Run("GET /healthz returns 200 with X-Request-ID and security headers", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, newLocalReq(http.MethodGet, "/healthz"))

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		if rec.Header().Get(response.RequestIDHeader) == "" {
			t.Fatalf("expected X-Request-ID header")
		}
		if rec.Header().Get("X-Content-Type-Options") != "nosniff" {
			t.Errorf("expected X-Content-Type-Options=nosniff")
		}
		if rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("expected Cache-Control=no-store")
		}
	})

	t.Run("F04 GET /api/v1/health returns frontend-compatible data envelope", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, newLocalReq(http.MethodGet, "/api/v1/health"))

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		var body struct {
			Data struct {
				Status string `json:"status"`
				Mode   string `json:"mode"`
			} `json:"data"`
			RequestID string `json:"request_id"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if body.Data.Status != "ok" || body.Data.Mode != "faculty-snapshot" {
			t.Errorf("unexpected /api/v1/health payload: %+v", body)
		}
		if body.RequestID != rec.Header().Get(response.RequestIDHeader) {
			t.Errorf("request_id mismatch between header and body")
		}
	})

	t.Run("S01 rejects disallowed Host with 403 invalid_host", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/api/v1/health", nil)
		req.Host = "evil.example"
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeInvalidHost {
			t.Errorf("error.code = %q, want %q", env.Error.Code, response.CodeInvalidHost)
		}
	})

	t.Run("405 method_not_allowed on POST /api/v1/health", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, newLocalReq(http.MethodPost, "/api/v1/health"))

		if rec.Code != http.StatusMethodNotAllowed {
			t.Fatalf("status = %d, want 405", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeMethodNotAllowed {
			t.Errorf("error.code = %q, want %q", env.Error.Code, response.CodeMethodNotAllowed)
		}
	})

	t.Run("unknown route returns unified 404 error envelope", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, newLocalReq(http.MethodGet, "/api/v1/does-not-exist"))

		if rec.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal 404 body: %v", err)
		}
		if env.Error.Code != response.CodeNotFound {
			t.Errorf("error.code = %q, want %q", env.Error.Code, response.CodeNotFound)
		}
		if env.RequestID != rec.Header().Get(response.RequestIDHeader) {
			t.Errorf("request_id mismatch between header and body")
		}
	})
}
