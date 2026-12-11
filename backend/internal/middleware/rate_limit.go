package middleware

import (
	"context"
	"math"
	"strconv"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// RateLimitStore abstracts Redis or in-memory rate limiting.
type RateLimitStore interface {
	Allow(ctx context.Context, key string, limit int, window time.Duration) (allowed bool, remaining int, retryAfter time.Duration, err error)
}

// RateLimit enforces per-client-IP rate limiting for a given scope, returning
// 429 rate_limited when exceeded (docs/frontend/security.md SR-03 / S10).
func RateLimit(store RateLimitStore, scope string, limit int, window time.Duration) gin.HandlerFunc {
	if store == nil || limit <= 0 || window <= 0 {
		return func(c *gin.Context) { c.Next() }
	}

	return func(c *gin.Context) {
		clientIP := c.ClientIP()
		if clientIP == "" {
			clientIP = "unknown"
		}
		key := scope + ":" + clientIP

		allowed, remaining, retryAfter, err := store.Allow(c.Request.Context(), key, limit, window)
		if err != nil {
			// Fail open on transient cache outage only? No — for generation/auth protection,
			// log via Gin error and return 503 so limits cannot be trivially bypassed.
			_ = c.Error(err)
			response.ServiceUnavailable(c, "rate limiting service unavailable")
			c.Abort()
			return
		}

		c.Writer.Header().Set("X-RateLimit-Limit", strconv.Itoa(limit))
		c.Writer.Header().Set("X-RateLimit-Remaining", strconv.Itoa(remaining))

		if !allowed {
			secs := int(math.Ceil(retryAfter.Seconds()))
			if secs < 1 {
				secs = 1
			}
			c.Writer.Header().Set("Retry-After", strconv.Itoa(secs))
			response.TooManyRequests(c, "too many requests; please try again later")
			c.Abort()
			return
		}

		c.Next()
	}
}
