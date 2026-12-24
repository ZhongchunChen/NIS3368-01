package middleware

import (
	"net/http"
	"time"

	"github.com/gin-gonic/gin"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// MatchStats is deliberately restricted to counts, booleans and timings.
// No query text, preference values, appointment IDs or session tokens.
type MatchStats struct {
	Catalog, Filter, Recall, Score, Explain, Cache     time.Duration
	Eligible, Candidates, Evaluated, Returned, Reasons int
	Semantic, Keywords, Replay, Charged                bool
}

const matchStatsKey = "jl.match.stats"

func TrackMatch(c *gin.Context) *MatchStats {
	if value, ok := c.Get(matchStatsKey); ok {
		return value.(*MatchStats)
	}
	stats := &MatchStats{}
	c.Set(matchStatsKey, stats)
	return stats
}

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
			zap.String("service", "backend"), zap.String("request_id", response.RequestID(c)),
			zap.String("method", c.Request.Method),
			zap.String("route", c.FullPath()),
			zap.Int("status", status),
			zap.Duration("latency", latency), zap.Int64("latency_ms", latency.Milliseconds()),
			zap.Int("bytes", c.Writer.Size()),
		}
		if value, ok := c.Get(matchStatsKey); ok {
			stats := value.(*MatchStats)
			fields = append(fields,
				zap.Duration("match_catalog", stats.Catalog), zap.Duration("match_filter", stats.Filter),
				zap.Duration("match_recall", stats.Recall), zap.Duration("match_score", stats.Score),
				zap.Duration("match_explain", stats.Explain), zap.Duration("match_cache", stats.Cache),
				zap.Int("match_eligible", stats.Eligible), zap.Int("match_candidates", stats.Candidates),
				zap.Int("match_evaluated", stats.Evaluated), zap.Int("match_returned", stats.Returned),
				zap.Int("match_reasons", stats.Reasons), zap.Bool("match_semantic", stats.Semantic),
				zap.Bool("match_keywords", stats.Keywords), zap.Bool("match_replay", stats.Replay),
				zap.Bool("match_charged", stats.Charged))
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
					zap.String("service", "backend"), zap.String("request_id", response.RequestID(c)),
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
