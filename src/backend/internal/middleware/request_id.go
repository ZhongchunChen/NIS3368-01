package middleware

import (
	"context"
	"crypto/rand"
	"fmt"
	"strings"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type requestIDCtxKey struct{}

const maxRequestIDLen = 128

// RequestID ensures every request has a sanitized X-Request-ID propagated in
// Gin context, request context, and response headers.
func RequestID() gin.HandlerFunc {
	return func(c *gin.Context) {
		id := strings.TrimSpace(c.GetHeader(response.RequestIDHeader))
		if !isValidRequestID(id) {
			id = newUUIDv4()
		}

		c.Set(response.RequestIDContextKey, id)
		ctx := context.WithValue(c.Request.Context(), requestIDCtxKey{}, id)
		c.Request = c.Request.WithContext(ctx)
		c.Writer.Header().Set(response.RequestIDHeader, id)

		c.Next()
	}
}

// RequestIDFromContext retrieves the request ID stored in a standard context.Context.
func RequestIDFromContext(ctx context.Context) string {
	if ctx == nil {
		return ""
	}
	if v, ok := ctx.Value(requestIDCtxKey{}).(string); ok {
		return v
	}
	return ""
}

func isValidRequestID(id string) bool {
	if id == "" || len(id) > maxRequestIDLen {
		return false
	}
	for i := 0; i < len(id); i++ {
		ch := id[i]
		isAlphaNum := (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9')
		isSafePunct := ch == '-' || ch == '_' || ch == '.'
		if !isAlphaNum && !isSafePunct {
			return false
		}
	}
	return true
}

func newUUIDv4() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "00000000-0000-4000-8000-000000000000"
	}
	b[6] = (b[6] & 0x0f) | 0x40 // version 4
	b[8] = (b[8] & 0x3f) | 0x80 // variant RFC 4122
	return fmt.Sprintf("%08x-%04x-%04x-%04x-%012x",
		b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}
