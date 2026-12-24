package response

import (
	"net/http"

	"github.com/gin-gonic/gin"
)

const (
	RequestIDHeader     = "X-Request-ID"
	RequestIDContextKey = "request_id"
)

// Stable snake_case error codes aligned with docs/frontend/api.md and docs/frontend/security.md.
const (
	CodeInvalidParam         = "invalid_parameter"
	CodeUnknownParam         = "unknown_parameter"
	CodeInvalidField         = "invalid_field"
	CodeInvalidJSON          = "invalid_json"
	CodeInvalidBody          = "invalid_body"
	CodeInvalidURL           = "invalid_url"
	CodeEmptyProfile         = "empty_profile"
	CodeUnauthorized         = "unauthorized"
	CodeForbidden            = "forbidden"
	CodeInvalidHost          = "invalid_host"
	CodeInvalidOrigin        = "invalid_origin"
	CodeNotFound             = "not_found"
	CodeAdvisorNotFound      = "advisor_not_found"
	CodeMethodNotAllowed     = "method_not_allowed"
	CodeConflict             = "conflict"
	CodeBodyTooLarge         = "body_too_large"
	CodeUnsupportedMediaType = "unsupported_media_type"
	CodeRateLimited          = "rate_limited"
	CodeNoSnapshot           = "no_snapshot"
	CodeServiceUnavailable   = "service_unavailable"
	CodeInternalError        = "internal_error"
)

// SuccessEnvelope matches frontend/public/api-client.js (`payload.data`).
type SuccessEnvelope struct {
	Data      any    `json:"data"`
	RequestID string `json:"request_id,omitempty"`
}

// ErrorDetail carries a stable machine-readable code and user-safe message.
type ErrorDetail struct {
	Code    string `json:"code"`
	Message string `json:"message"`
	Details any    `json:"details,omitempty"`
}

// ErrorEnvelope matches frontend/public/api-client.js (`payload.error.message`).
type ErrorEnvelope struct {
	Error     ErrorDetail `json:"error"`
	RequestID string      `json:"request_id,omitempty"`
}

// RequestID extracts the request ID stored in Gin's context, if present.
func RequestID(c *gin.Context) string {
	if c == nil {
		return ""
	}
	if v, ok := c.Get(RequestIDContextKey); ok {
		if s, ok := v.(string); ok {
			return s
		}
	}
	return ""
}

// OK writes a 200 OK JSON response with `{"data": ...}`.
func OK(c *gin.Context, data any) {
	if data == nil {
		data = gin.H{}
	}
	c.JSON(http.StatusOK, SuccessEnvelope{
		Data:      data,
		RequestID: RequestID(c),
	})
}

// Created writes a 201 Created JSON response with `{"data": ...}`.
func Created(c *gin.Context, data any) {
	if data == nil {
		data = gin.H{}
	}
	c.JSON(http.StatusCreated, SuccessEnvelope{
		Data:      data,
		RequestID: RequestID(c),
	})
}

// Error writes a JSON error response with `{"error": {"code": ..., "message": ...}}`.
func Error(c *gin.Context, httpStatus int, code, message string) {
	c.JSON(httpStatus, ErrorEnvelope{
		Error: ErrorDetail{
			Code:    code,
			Message: message,
		},
		RequestID: RequestID(c),
	})
}

// ErrorWithDetails writes a JSON error response carrying structured non-sensitive details.
func ErrorWithDetails(c *gin.Context, httpStatus int, code, message string, details any) {
	c.JSON(httpStatus, ErrorEnvelope{
		Error: ErrorDetail{
			Code:    code,
			Message: message,
			Details: details,
		},
		RequestID: RequestID(c),
	})
}

func BadRequest(c *gin.Context, code, message string) {
	if code == "" {
		code = CodeInvalidParam
	}
	Error(c, http.StatusBadRequest, code, message)
}

func Unauthorized(c *gin.Context, message string) {
	Error(c, http.StatusUnauthorized, CodeUnauthorized, message)
}

func Forbidden(c *gin.Context, code, message string) {
	if code == "" {
		code = CodeForbidden
	}
	Error(c, http.StatusForbidden, code, message)
}

func NotFound(c *gin.Context, code, message string) {
	if code == "" {
		code = CodeNotFound
	}
	Error(c, http.StatusNotFound, code, message)
}

func MethodNotAllowed(c *gin.Context, message string) {
	Error(c, http.StatusMethodNotAllowed, CodeMethodNotAllowed, message)
}

func Conflict(c *gin.Context, message string) {
	Error(c, http.StatusConflict, CodeConflict, message)
}

func PayloadTooLarge(c *gin.Context, message string) {
	Error(c, http.StatusRequestEntityTooLarge, CodeBodyTooLarge, message)
}

func UnsupportedMediaType(c *gin.Context, message string) {
	Error(c, http.StatusUnsupportedMediaType, CodeUnsupportedMediaType, message)
}

func TooManyRequests(c *gin.Context, message string) {
	Error(c, http.StatusTooManyRequests, CodeRateLimited, message)
}

func ServiceUnavailable(c *gin.Context, message string) {
	Error(c, http.StatusServiceUnavailable, CodeServiceUnavailable, message)
}

func InternalError(c *gin.Context, message string) {
	Error(c, http.StatusInternalServerError, CodeInternalError, message)
}
