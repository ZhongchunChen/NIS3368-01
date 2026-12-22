package middleware

import (
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// Logger writes structured request completion logs using zap.
func Logger(log *zap.Logger) gin.HandlerFunc {
	if log == nil {
		log = zap.NewNop()
	}

	return func(c *gin.Context) {
		start := time.Now()

		c.Next()

		latency := time.Since(start)
		status := c.Writer.Status()

		fields := []zap.Field{
			zap.String("request_id", response.RequestID(c)),
			zap.String("method", c.Request.Method),
			zap.String("route", c.FullPath()),
			zap.Int("status", status),
			zap.Duration("latency", latency),
			zap.Int("bytes", c.Writer.Size()),
		}
		if len(c.Errors) > 0 {
			fields = append(fields, zap.Int("error_count", len(c.Errors)))
		}

		switch {
		case status >= http.StatusInternalServerError:
			log.Error("http request completed", fields...)
		case status >= http.StatusBadRequest:
			log.Warn("http request completed", fields...)
		default:
			log.Info("http request completed", fields...)
		}
	}
}

// Recovery catches panics, logs them with the request ID, and returns a unified
// 500 JSON error response without exposing internal stack traces to clients.
func Recovery(log *zap.Logger) gin.HandlerFunc {
	if log == nil {
		log = zap.NewNop()
	}

	return func(c *gin.Context) {
		defer func() {
			if rec := recover(); rec != nil {
				log.Error("panic recovered",
					zap.String("request_id", response.RequestID(c)),
					zap.String("method", c.Request.Method),
					zap.String("route", c.FullPath()),
				)
				if !c.Writer.Written() {
					response.InternalError(c, "internal server error")
				}
				c.Abort()
			}
		}()

		c.Next()
	}
}
