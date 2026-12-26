package response

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestSuccessEnvelopes(t *testing.T) {
	gin.SetMode(gin.TestMode)

	cases := []struct {
		name       string
		handler    gin.HandlerFunc
		wantStatus int
	}{
		{
			name: "OK with payload",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-101")
				OK(c, map[string]string{"status": "ok"})
			},
			wantStatus: http.StatusOK,
		},
		{
			name: "OK with nil defaults to object",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-102")
				OK(c, nil)
			},
			wantStatus: http.StatusOK,
		},
		{
			name: "Created with payload",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-103")
				Created(c, map[string]string{"id": "abc"})
			},
			wantStatus: http.StatusCreated,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			r := gin.New()
			r.GET("/test", tc.handler)

			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/test", nil))

			if rec.Code != tc.wantStatus {
				t.Fatalf("status = %d, want %d", rec.Code, tc.wantStatus)
			}

			// Verify strict frontend api-client.js contract: payload.data is a JSON object.
			var raw map[string]any
			if err := json.Unmarshal(rec.Body.Bytes(), &raw); err != nil {
				t.Fatalf("invalid json: %v", err)
			}
			if _, ok := raw["data"].(map[string]any); !ok {
				t.Errorf("expected data to be a JSON object, got %T (%v)", raw["data"], raw["data"])
			}
			if _, hasErr := raw["error"]; hasErr {
				t.Errorf("success response must not contain error field")
			}
			if raw["request_id"] == "" {
				t.Errorf("expected request_id to be populated")
			}
		})
	}
}

func TestErrorEnvelopes(t *testing.T) {
	gin.SetMode(gin.TestMode)

	cases := []struct {
		name       string
		handler    gin.HandlerFunc
		wantStatus int
		wantCode   string
		wantMsg    string
	}{
		{
			name: "BadRequest",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-201")
				BadRequest(c, CodeInvalidParam, "invalid page parameter")
			},
			wantStatus: http.StatusBadRequest,
			wantCode:   CodeInvalidParam,
			wantMsg:    "invalid page parameter",
		},
		{
			name: "MethodNotAllowed",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-202")
				MethodNotAllowed(c, "method not allowed")
			},
			wantStatus: http.StatusMethodNotAllowed,
			wantCode:   CodeMethodNotAllowed,
			wantMsg:    "method not allowed",
		},
		{
			name: "PayloadTooLarge",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-203")
				PayloadTooLarge(c, "request body exceeds 16 KiB")
			},
			wantStatus: http.StatusRequestEntityTooLarge,
			wantCode:   CodeBodyTooLarge,
			wantMsg:    "request body exceeds 16 KiB",
		},
		{
			name: "UnsupportedMediaType",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-204")
				UnsupportedMediaType(c, "Content-Type must be application/json")
			},
			wantStatus: http.StatusUnsupportedMediaType,
			wantCode:   CodeUnsupportedMediaType,
			wantMsg:    "Content-Type must be application/json",
		},
		{
			name: "TooManyRequests",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-205")
				TooManyRequests(c, "rate limit exceeded")
			},
			wantStatus: http.StatusTooManyRequests,
			wantCode:   CodeRateLimited,
			wantMsg:    "rate limit exceeded",
		},
		{
			name: "ServiceUnavailable",
			handler: func(c *gin.Context) {
				c.Set(RequestIDContextKey, "req-206")
				ServiceUnavailable(c, "service unavailable")
			},
			wantStatus: http.StatusServiceUnavailable,
			wantCode:   CodeServiceUnavailable,
			wantMsg:    "service unavailable",
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			r := gin.New()
			r.GET("/test", tc.handler)

			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/test", nil))

			if rec.Code != tc.wantStatus {
				t.Fatalf("status = %d, want %d", rec.Code, tc.wantStatus)
			}

			var env ErrorEnvelope
			if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
				t.Fatalf("invalid json: %v", err)
			}
			if env.Error.Code != tc.wantCode {
				t.Errorf("error.code = %q, want %q", env.Error.Code, tc.wantCode)
			}
			if env.Error.Message != tc.wantMsg {
				t.Errorf("error.message = %q, want %q", env.Error.Message, tc.wantMsg)
			}
			if env.RequestID == "" {
				t.Errorf("expected request_id to be populated")
			}
		})
	}
}
