package middleware

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type fakeRateLimitStore struct {
	now     time.Time
	windows map[string]struct {
		start time.Time
		count int
	}
}

func (f *fakeRateLimitStore) Allow(ctx context.Context, key string, limit int, window time.Duration) (bool, int, time.Duration, error) {
	entry, ok := f.windows[key]
	if !ok || f.now.Sub(entry.start) >= window {
		entry = struct {
			start time.Time
			count int
		}{start: f.now, count: 0}
	}
	entry.count++
	f.windows[key] = entry
	remainingTTL := window - f.now.Sub(entry.start)
	if entry.count > limit {
		return false, 0, remainingTTL, nil
	}
	return true, limit - entry.count, remainingTTL, nil
}

func TestRateLimit_S10LimitAndWindowRecovery(t *testing.T) {
	gin.SetMode(gin.TestMode)

	store := &fakeRateLimitStore{
		now: time.Date(2026, 12, 11, 18, 0, 0, 0, time.UTC),
		windows: make(map[string]struct {
			start time.Time
			count int
		}),
	}

	r := gin.New()
	r.Use(RequestID())
	r.POST("/api/v1/matches", RateLimit(store, "generation", 2, time.Minute), func(c *gin.Context) {
		response.OK(c, gin.H{"ok": true})
	})

	call := func() *httptest.ResponseRecorder {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/api/v1/matches", nil)
		req.RemoteAddr = "127.0.0.1:55555"
		r.ServeHTTP(rec, req)
		return rec
	}

	// First two requests succeed
	if rec := call(); rec.Code != http.StatusOK || rec.Header().Get("X-RateLimit-Remaining") != "1" {
		t.Fatalf("req 1: status=%d remaining=%s", rec.Code, rec.Header().Get("X-RateLimit-Remaining"))
	}
	if rec := call(); rec.Code != http.StatusOK || rec.Header().Get("X-RateLimit-Remaining") != "0" {
		t.Fatalf("req 2: status=%d remaining=%s", rec.Code, rec.Header().Get("X-RateLimit-Remaining"))
	}

	// Third request in same window returns 429 rate_limited with Retry-After
	rec3 := call()
	if rec3.Code != http.StatusTooManyRequests {
		t.Fatalf("req 3 status = %d, want 429", rec3.Code)
	}
	if rec3.Header().Get("Retry-After") == "" {
		t.Errorf("expected Retry-After header on 429")
	}
	var env response.ErrorEnvelope
	if err := json.Unmarshal(rec3.Body.Bytes(), &env); err != nil {
		t.Fatalf("unmarshal 429: %v", err)
	}
	if env.Error.Code != response.CodeRateLimited {
		t.Errorf("error.code = %q, want %q", env.Error.Code, response.CodeRateLimited)
	}

	// After window elapses, requests recover (S10)
	store.now = store.now.Add(61 * time.Second)
	if rec4 := call(); rec4.Code != http.StatusOK {
		t.Fatalf("post-window recovery status = %d, want 200", rec4.Code)
	}
}
