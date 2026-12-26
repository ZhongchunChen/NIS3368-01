package middleware

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
	"go.uber.org/zap/zapcore"
	"go.uber.org/zap/zaptest/observer"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

func TestRequestID_GeneratesAndPropagates(t *testing.T) {
	gin.SetMode(gin.TestMode)
	r := gin.New()
	r.Use(RequestID())

	var ctxID string
	r.GET("/ping", func(c *gin.Context) {
		ctxID = RequestIDFromContext(c.Request.Context())
		response.OK(c, gin.H{"gin_id": response.RequestID(c)})
	})

	rec := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/ping", nil)
	r.ServeHTTP(rec, req)

	hdrID := rec.Header().Get(response.RequestIDHeader)
	if len(hdrID) != 36 {
		t.Fatalf("expected generated UUIDv4 of length 36, got %q", hdrID)
	}
	if ctxID != hdrID {
		t.Errorf("context request_id = %q, header = %q", ctxID, hdrID)
	}

	var env response.SuccessEnvelope
	if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
		t.Fatalf("unmarshal response: %v", err)
	}
	if env.RequestID != hdrID {
		t.Errorf("body request_id = %q, header = %q", env.RequestID, hdrID)
	}
}

func TestRequestID_PreservesValidAndSanitizesInvalid(t *testing.T) {
	gin.SetMode(gin.TestMode)
	r := gin.New()
	r.Use(RequestID())
	r.GET("/ping", func(c *gin.Context) {
		response.OK(c, nil)
	})

	t.Run("preserves valid incoming header", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/ping", nil)
		req.Header.Set(response.RequestIDHeader, "nginx-req_01.abc")
		r.ServeHTTP(rec, req)

		if got := rec.Header().Get(response.RequestIDHeader); got != "nginx-req_01.abc" {
			t.Errorf("X-Request-ID = %q, want nginx-req_01.abc", got)
		}
	})

	t.Run("replaces unsafe header with generated UUID", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/ping", nil)
		req.Header.Set(response.RequestIDHeader, "bad id with spaces; DROP TABLE")
		r.ServeHTTP(rec, req)

		got := rec.Header().Get(response.RequestIDHeader)
		if got == "bad id with spaces; DROP TABLE" || len(got) != 36 {
			t.Errorf("expected sanitized UUIDv4 replacement, got %q", got)
		}
	})

	t.Run("replaces overly long header", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/ping", nil)
		req.Header.Set(response.RequestIDHeader, strings.Repeat("a", 200))
		r.ServeHTTP(rec, req)

		got := rec.Header().Get(response.RequestIDHeader)
		if len(got) != 36 {
			t.Errorf("expected UUIDv4 replacement for oversized header, got len=%d", len(got))
		}
	})
}

func TestLoggerAndRecovery(t *testing.T) {
	gin.SetMode(gin.TestMode)
	core, logs := observer.New(zapcore.DebugLevel)
	log := zap.New(core)

	r := gin.New()
	r.Use(RequestID())
	r.Use(Logger(log))
	r.Use(Recovery(log))

	r.GET("/ok", func(c *gin.Context) {
		response.OK(c, nil)
	})
	r.GET("/bad", func(c *gin.Context) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid")
	})
	r.GET("/panic", func(c *gin.Context) {
		panic("sensitive internal stack secret")
	})

	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/ok", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("/ok status = %d, want 200", rec.Code)
	}

	rec = httptest.NewRecorder()
	r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/bad", nil))
	if rec.Code != http.StatusBadRequest {
		t.Fatalf("/bad status = %d, want 400", rec.Code)
	}

	rec = httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/panic", nil)
	req.Header.Set(response.RequestIDHeader, "panic-req-1")
	r.ServeHTTP(rec, req)
	if rec.Code != http.StatusInternalServerError {
		t.Fatalf("/panic status = %d, want 500", rec.Code)
	}
	if strings.Contains(rec.Body.String(), "sensitive internal stack secret") {
		t.Fatalf("panic message leaked into HTTP response: %s", rec.Body.String())
	}
	var env response.ErrorEnvelope
	if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
		t.Fatalf("unmarshal panic response: %v", err)
	}
	if env.Error.Code != response.CodeInternalError || env.RequestID != "panic-req-1" {
		t.Errorf("unexpected panic envelope: %+v", env)
	}

	entries := logs.All()
	if len(entries) < 4 {
		t.Fatalf("expected at least 4 log entries, got %d", len(entries))
	}
	if entries[0].Level != zapcore.InfoLevel {
		t.Errorf("entry 0 level = %v, want Info", entries[0].Level)
	}
	if entries[1].Level != zapcore.WarnLevel {
		t.Errorf("entry 1 level = %v, want Warn", entries[1].Level)
	}
	if entries[2].Level != zapcore.ErrorLevel {
		t.Errorf("entry 2 level = %v, want Error", entries[2].Level)
	}
}

func TestSecurityMiddleware_HostOriginAndHeaders(t *testing.T) {
	gin.SetMode(gin.TestMode)
	r := gin.New()
	r.Use(RequestID())
	r.Use(SecurityHeaders())
	r.Use(HostAllowlist([]string{"127.0.0.1:8080", "localhost:8080"}))

	r.GET("/ok", func(c *gin.Context) {
		response.OK(c, gin.H{"ok": true})
	})
	r.POST("/gen", SameOrigin([]string{"http://127.0.0.1:8080", "http://localhost:8080"}), func(c *gin.Context) {
		response.OK(c, gin.H{"ok": true})
	})

	t.Run("S11 security headers applied on normal response", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/ok", nil)
		req.Host = "127.0.0.1:8080"
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		if rec.Header().Get("X-Content-Type-Options") != "nosniff" {
			t.Errorf("missing nosniff header")
		}
		if rec.Header().Get("X-Frame-Options") != "DENY" {
			t.Errorf("missing X-Frame-Options DENY")
		}
		if rec.Header().Get("Referrer-Policy") != "no-referrer" {
			t.Errorf("missing Referrer-Policy no-referrer")
		}
		if rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("missing Cache-Control no-store")
		}
	})

	t.Run("S01 rejects unknown host with 403", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/ok", nil)
		req.Host = "other.example"
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeInvalidHost {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeInvalidHost)
		}
	})

	t.Run("S02 rejects cross-origin POST with 403", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "https://other.example")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
	})

	t.Run("S03 rejects missing origin POST with 403", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "127.0.0.1:8080"
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
	})

	t.Run("allows same-origin POST on 127.0.0.1", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
	})

	t.Run("allows same-origin POST on localhost", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "localhost:8080"
		req.Header.Set("Origin", "http://localhost:8080")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
	})

	t.Run("rejects mismatched Origin vs Host across two individually allowed origins", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "localhost:8080"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeInvalidOrigin {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeInvalidOrigin)
		}
	})

	t.Run("rejects disallowed scheme even when Host matches", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "https://127.0.0.1:8080")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
	})

	t.Run("rejects Sec-Fetch-Site cross-site even when Host and Origin match", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/gen", nil)
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		req.Header.Set("Sec-Fetch-Site", "cross-site")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
	})
}

func TestDecodeStrictJSON(t *testing.T) {
	gin.SetMode(gin.TestMode)

	type sampleReq struct {
		Direction string `json:"direction"`
	}

	r := gin.New()
	r.POST("/strict", func(c *gin.Context) {
		var body sampleReq
		if !DecodeStrictJSON(c, 16*1024, &body) {
			return
		}
		response.OK(c, gin.H{"direction": body.Direction})
	})

	t.Run("S04 rejects non-JSON Content-Type with 415", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/strict", strings.NewReader(`{"direction":"nlp"}`))
		req.Header.Set("Content-Type", "text/plain")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusUnsupportedMediaType {
			t.Fatalf("status = %d, want 415", rec.Code)
		}
	})

	t.Run("S05 rejects unknown extra field without echoing secret value", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/strict", strings.NewReader(`{"direction":"nlp","contact":"synthetic-contact-value"}`))
		req.Header.Set("Content-Type", "application/json")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusBadRequest {
			t.Fatalf("status = %d, want 400", rec.Code)
		}
		if strings.Contains(rec.Body.String(), "synthetic-contact-value") || strings.Contains(rec.Body.String(), "contact") {
			t.Fatalf("rejected field leaked in response: %s", rec.Body.String())
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeInvalidBody {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeInvalidBody)
		}
	})

	t.Run("S07 rejects streaming body over 16 KiB with 413", func(t *testing.T) {
		rec := httptest.NewRecorder()
		oversized := bytes.Repeat([]byte("a"), 16*1024+1)
		req := httptest.NewRequest(http.MethodPost, "/strict", bytes.NewReader(oversized))
		req.ContentLength = -1 // simulate chunked/streaming body
		req.Header.Set("Content-Type", "application/json")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusRequestEntityTooLarge {
			t.Fatalf("status = %d, want 413", rec.Code)
		}
	})

	t.Run("accepts valid UTF-8 JSON object", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/strict", strings.NewReader(`{"direction":"模型压缩"}`))
		req.Header.Set("Content-Type", "application/json; charset=utf-8")
		r.ServeHTTP(rec, req)

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
	})
}

func TestRejectAmbiguousHeaders(t *testing.T) {
	r := gin.New()
	r.Use(RequestID(), HostAllowlist([]string{"example.com"}))
	r.GET("/", func(c *gin.Context) { c.Status(204) })
	for _, name := range []string{"Authorization", "Origin", "Sec-Fetch-Site", "Content-Type", "Idempotency-Key"} {
		for _, fields := range [][]string{{"first", "second"}, {"first, second"}, {"first"}} {
			req := httptest.NewRequest("GET", "/", nil)
			req.Header[http.CanonicalHeaderKey(name)] = fields
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, req)
			want := 400
			if len(fields) == 1 && fields[0] == "first" {
				want = 204
			}
			if rec.Code != want || strings.Contains(rec.Body.String(), "first") || rec.Header().Get("X-Request-ID") == "" {
				t.Errorf("%s: %d, want %d", name, rec.Code, want)
			}
		}
	}
}
