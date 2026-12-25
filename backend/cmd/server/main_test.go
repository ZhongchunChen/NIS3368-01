package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type countingRateLimitStore struct {
	counts map[string]int
}

type trafficSample []int

func (s *trafficSample) Record(status int, _ time.Duration) { *s = append(*s, status) }

func routerTestConfig(t *testing.T) config.Config {
	t.Helper()
	cfg, err := config.LoadFromEnv(func(key string) (string, bool) {
		if key == "APP_ENV" {
			return "test", true
		}
		return "", false
	})
	if err != nil {
		t.Fatal(err)
	}
	return cfg
}

func TestTrafficExcludesOnlyRegisteredProbes(t *testing.T) {
	cfg := routerTestConfig(t)
	var sample trafficSample
	router := newRouter(cfg, zap.NewNop(), RouterDeps{Traffic: &sample})
	for _, target := range []string{"/healthz", "/readyz", "/api/v1/health", "/api/v2/health", "/api/unknown"} {
		w := httptest.NewRecorder()
		router.ServeHTTP(w, newLocalReq(http.MethodGet, target))
		if w.Code == http.StatusBadRequest {
			t.Fatalf("unexpected request rejection at %s: %s", target, w.Body)
		}
	}
	if len(sample) != 1 || sample[0] != 404 {
		t.Fatalf("unexpected traffic statuses: %v", sample)
	}
}

func newLocalReq(method, target string) *http.Request {
	req := httptest.NewRequest(method, target, nil)
	req.Host = "127.0.0.1:8080"
	return req
}

func (c *countingRateLimitStore) Allow(ctx context.Context, key string, limit int, window time.Duration) (bool, int, time.Duration, error) {
	c.counts[key]++
	if c.counts[key] > limit {
		return false, 0, window, nil
	}
	return true, limit - c.counts[key], window, nil
}

func TestRouter_HealthSecurityAndErrors(t *testing.T) {
	cfg := routerTestConfig(t)
	r := newRouter(cfg, zap.NewNop(), RouterDeps{})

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

func TestRouter_SpoofedXForwardedForCannotBypassRateLimit(t *testing.T) {
	cfg, err := config.LoadFromEnv(func(key string) (string, bool) {
		switch key {
		case "APP_ENV":
			return "test", true
		case "RATE_LIMIT_GENERATION_PER_MIN":
			return "2", true
		default:
			return "", false
		}
	})
	if err != nil {
		t.Fatalf("LoadFromEnv: %v", err)
	}

	rlStore := &countingRateLimitStore{counts: make(map[string]int)}
	genH := handler.NewGenerationHandler(nil, nil, cfg.Security.MaxJSONBodyBytes)
	r := newRouter(cfg, zap.NewNop(), RouterDeps{
		RateLimiter:       rlStore,
		GenerationHandler: genH,
	})

	spoofedIPs := []string{"198.51.100.1", "198.51.100.2", "198.51.100.3"}
	for i, xff := range spoofedIPs {
		req := httptest.NewRequest(http.MethodPost, "/api/v1/matches", strings.NewReader(`{}`))
		req.Host = "127.0.0.1:8080"
		req.RemoteAddr = "203.0.113.55:44321"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Forwarded-For", xff)

		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, req)

		if i < 2 && rec.Code == http.StatusTooManyRequests {
			t.Fatalf("request %d unexpectedly rate-limited", i+1)
		}
		if i == 2 && rec.Code != http.StatusTooManyRequests {
			t.Fatalf("request 3 with rotated X-Forwarded-For=%s bypassed rate limit: status=%d, want 429", xff, rec.Code)
		}
	}
}

func TestAccountCompatibilitySharesLimitsAndDoesNotNeedSnapshots(t *testing.T) {
	t.Setenv("RECAPTCHA_SITE_KEY", "site")
	t.Setenv("RECAPTCHA_SECRET_KEY", "secret")
	for _, legacy := range []bool{true, false} {
		cfg, err := config.LoadFromEnv(func(k string) (string, bool) {
			switch k {
			case "APP_ENV":
				return "test", true
			case "LEGACY_API_ENABLED":
				if legacy {
					return "true", true
				}
				return "false", true
			case "RATE_LIMIT_AUTH_PER_MIN":
				return "1", true
			}
			return "", false
		})
		if err != nil {
			t.Fatal(err)
		}
		router := newRouter(cfg, zap.NewNop(), RouterDeps{AuthHandler: handler.NewAuthHandler(nil, 16384), RateLimiter: &countingRateLimitStore{counts: map[string]int{}}})
		call := func(method, path string, want int) {
			t.Helper()
			req := httptest.NewRequest(method, path, strings.NewReader("{}"))
			req.Host = "127.0.0.1:8080"
			req.Header.Set("Origin", "http://127.0.0.1:8080")
			req.Header.Set("Content-Type", "application/json")
			w := httptest.NewRecorder()
			router.ServeHTTP(w, req)
			if w.Code != want || strings.Contains(w.Body.String(), "secret") {
				t.Fatal(path, w.Code, w.Body.String())
			}
		}
		call("GET", "/api/v2/health", 200)
		call("GET", "/api/v2/auth/recaptcha", 200)
		call("POST", "/api/v2/auth/login", 400)
		if legacy {
			call("GET", "/api/v1/auth/recaptcha", 200)
			call("POST", "/api/v1/auth/login", 429)

			req := httptest.NewRequest("GET", "/api/v1/auth/recaptcha", nil)
			req.Host = "127.0.0.1:8080"
			w := httptest.NewRecorder()
			router.ServeHTTP(w, req)
			if w.Header().Get("Deprecation") != "true" || w.Header().Get("Link") != `</api/v2/auth/recaptcha>; rel="successor-version"` {
				t.Fatalf("expected legacy deprecation and successor headers, got Deprecation=%q Link=%q", w.Header().Get("Deprecation"), w.Header().Get("Link"))
			}

			reqV2 := httptest.NewRequest("GET", "/api/v2/auth/recaptcha", nil)
			reqV2.Host = "127.0.0.1:8080"
			wV2 := httptest.NewRecorder()
			router.ServeHTTP(wV2, reqV2)
			if wV2.Header().Get("Deprecation") != "" {
				t.Fatalf("v2 route must not emit Deprecation header, got %q", wV2.Header().Get("Deprecation"))
			}
		} else {
			call("GET", "/api/v1/auth/recaptcha", 404)
			call("POST", "/api/v1/auth/login", 404)
		}
	}
}
