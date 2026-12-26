package main

import (
	"strings"
	"time"

	"github.com/gin-gonic/gin"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// RouterDeps bundles optional/wired handlers and probes injected into the HTTP router.
type RouterDeps struct {
	Traffic            interface{ Record(int, time.Duration) }
	Feedback           *handler.Feedback
	V2                 *handler.V2
	ReadyChecks        map[string]handler.CheckFunc
	SnapshotDateFn     handler.SnapshotDateFunc
	Authenticator      middleware.TokenAuthenticator
	RateLimiter        middleware.RateLimitStore
	FilterHandler      *handler.FilterHandler
	SchoolHandler      *handler.SchoolHandler
	AdvisorHandler     *handler.AdvisorHandler
	RankingHandler     *handler.RankingHandler
	PublicationHandler *handler.PublicationHandler
	GenerationHandler  *handler.GenerationHandler
	AuthHandler        *handler.AuthHandler
}

// Keep v1 callable for rollback while clients migrate to the unified catalog.
func legacyDeprecation() gin.HandlerFunc {
	return func(c *gin.Context) {
		c.Header("Deprecation", "true")
		c.Next()
	}
}

func successor(path string) gin.HandlerFunc {
	return func(c *gin.Context) {
		target := path
		if target == "" {
			target = strings.Replace(c.Request.URL.Path, "/api/v1/", "/api/v2/", 1)
		}
		c.Header("Deprecation", "true")
		c.Header("Link", "<"+target+">; rel=\"successor-version\"")
		c.Next()
	}
}

func newRouter(cfg config.Config, log *zap.Logger, deps RouterDeps) *gin.Engine {
	if cfg.AppEnv == "production" {
		gin.SetMode(gin.ReleaseMode)
	} else if cfg.AppEnv == "test" {
		gin.SetMode(gin.TestMode)
	}

	r := gin.New()
	r.HandleMethodNotAllowed = true
	// Explicitly configure trusted proxies (nil by default so spoofed X-Forwarded-For
	// headers from untrusted peers cannot bypass IP rate limiting).
	if len(cfg.Security.TrustedProxies) > 0 {
		_ = r.SetTrustedProxies(cfg.Security.TrustedProxies)
	} else {
		_ = r.SetTrustedProxies(nil)
	}

	r.Use(middleware.RequestID())
	r.Use(middleware.SecurityHeaders())
	r.Use(middleware.Logger(log))
	if deps.Traffic != nil {
		r.Use(func(c *gin.Context) {
			start := time.Now()
			c.Next()
			switch c.FullPath() {
			case "/healthz", "/readyz", "/api/v1/health", "/api/v2/health":
				return
			}
			deps.Traffic.Record(c.Writer.Status(), time.Since(start))
		})
	}
	r.Use(middleware.Recovery(log))
	r.Use(middleware.HostAllowlist(cfg.Security.AllowedHosts))

	healthHandler := handler.NewHealthHandler(cfg.Location, deps.ReadyChecks, deps.SnapshotDateFn)
	r.GET("/healthz", healthHandler.Healthz)
	r.GET("/readyz", healthHandler.Readyz)

	sameOrigin := middleware.SameOrigin(cfg.Security.AllowedOrigins)

	v2 := r.Group("/api/v2")
	v2.GET("/health", healthHandler.Healthz)
	registerAccounts(v2, cfg, deps, sameOrigin)
	if h := deps.V2; h != nil {
		h.DisableMatching = cfg.DisableMatching
		v2.GET("/disciplines", h.Disciplines)
		v2.GET("/advisors", h.Advisors)
		v2.GET("/advisors/:appointmentId", h.Advisors)
		auth := middleware.OptionalAuthenticate(deps.Authenticator)
		v2.GET("/usage", auth, h.Usage)
		v2.POST("/drafts", sameOrigin, auth, middleware.RateLimit(deps.RateLimiter, "generation", cfg.RateLimit.GenerationPerMin, time.Minute), h.Template)
		if !cfg.DisableMatching {
			v2.POST("/matches", sameOrigin, auth, middleware.RateLimit(deps.RateLimiter, "generation", cfg.RateLimit.GenerationPerMin, time.Minute), h.Match)
			v2.POST("/matches/reorder", sameOrigin, auth, middleware.RateLimit(deps.RateLimiter, "reorder", 60, time.Minute), h.Reorder)
		}
	}
	if !cfg.DisableLegacyAPI {
		apiV1 := r.Group("/api/v1", legacyDeprecation())
		apiV1.GET("/health", successor("/api/v2/health"), healthHandler.APIHealth)

		if deps.FilterHandler != nil {
			apiV1.GET("/filters", successor("/api/v2/disciplines"), deps.FilterHandler.GetFilters)
		}
		if deps.SchoolHandler != nil {
			apiV1.GET("/snapshots", successor("/api/v2/disciplines"), deps.SchoolHandler.ListSnapshots)
			apiV1.GET("/schools", successor("/api/v2/disciplines"), deps.SchoolHandler.ListSchools)
			apiV1.GET("/schools/:school_key", successor("/api/v2/disciplines"), deps.SchoolHandler.GetSchool)
		}
		if deps.AdvisorHandler != nil {
			apiV1.GET("/advisors", successor("/api/v2/advisors"), deps.AdvisorHandler.ListAdvisors)
			apiV1.GET("/advisors/:id", successor("/api/v2/advisors"), deps.AdvisorHandler.GetAdvisor)
		}
		if deps.RankingHandler != nil {
			apiV1.GET("/rankings", successor("/api/v2/advisors"), deps.RankingHandler.GetRankings)
		}
		if deps.PublicationHandler != nil {
			apiV1.GET("/publications", deps.PublicationHandler.ListPublications)
			apiV1.GET("/stats/venues", deps.PublicationHandler.GetVenueStats)
		}
		if deps.GenerationHandler != nil {
			genRateLimit := middleware.RateLimit(deps.RateLimiter, "generation", cfg.RateLimit.GenerationPerMin, time.Minute)
			optionalAuth := middleware.OptionalAuthenticate(deps.Authenticator)
			if !cfg.DisableMatching {
				apiV1.POST("/matches", successor("/api/v2/matches"), sameOrigin, optionalAuth, genRateLimit, deps.GenerationHandler.Match)
			}
			apiV1.POST("/drafts", successor("/api/v2/drafts"), sameOrigin, optionalAuth, genRateLimit, deps.GenerationHandler.CreateDraft)
		}
		v1Accounts := apiV1.Group("", successor(""))
		registerAccounts(v1Accounts, cfg, deps, sameOrigin)
	}

	r.NoMethod(func(c *gin.Context) {
		response.MethodNotAllowed(c, "method not allowed")
	})
	r.NoRoute(func(c *gin.Context) {
		response.NotFound(c, response.CodeNotFound, "route not found")
	})

	return r
}

// Both versions share the exact authentication, CSRF and rate-limit chain.
// These handlers must stay independent of faculty snapshot availability.
func registerAccounts(api *gin.RouterGroup, cfg config.Config, deps RouterDeps, sameOrigin gin.HandlerFunc) {
	if deps.AuthHandler != nil {
		authRateLimit := middleware.RateLimit(deps.RateLimiter, "auth", cfg.RateLimit.AuthPerMin, time.Minute)
		authGroup := api.Group("/auth")
		captchaLimit := middleware.RateLimit(deps.RateLimiter, "captcha", 30, time.Minute)
		authGroup.GET("/recaptcha", captchaLimit, deps.AuthHandler.CaptchaConfig)
		authGroup.GET("/captcha/:id", captchaLimit, deps.AuthHandler.CaptchaImage)
		authGroup.POST("/register/confirm", sameOrigin, authRateLimit, deps.AuthHandler.ConfirmRegistration)
		authGroup.POST("/register", sameOrigin, authRateLimit, deps.AuthHandler.Register)
		authGroup.POST("/password-reset/request", sameOrigin, authRateLimit, deps.AuthHandler.ResetRequest)
		authGroup.POST("/password-reset/confirm", sameOrigin, authRateLimit, deps.AuthHandler.Confirm(mailer.Reset))
		authGroup.POST("/email-verification/confirm", sameOrigin, authRateLimit, deps.AuthHandler.Confirm(mailer.Verify))

		authGroup.POST("/login", sameOrigin, authRateLimit, deps.AuthHandler.Login)

		if deps.Authenticator != nil {
			requireAuth := middleware.Authenticate(deps.Authenticator)
			authGroup.POST("/email-change/confirm", sameOrigin, requireAuth, authRateLimit, deps.AuthHandler.Confirm(mailer.ChangeEmail))
			authGroup.POST("/session-reset/request", sameOrigin, requireAuth, middleware.RequireVerifiedEmail, authRateLimit, deps.AuthHandler.SessionReset)
			authGroup.POST("/session-reset/confirm", sameOrigin, requireAuth, middleware.RequireVerifiedEmail, authRateLimit, deps.AuthHandler.Confirm(mailer.SessionReset))
			authGroup.POST("/logout", sameOrigin, requireAuth, deps.AuthHandler.Logout)
			authGroup.POST("/change-password", sameOrigin, requireAuth, deps.AuthHandler.ChangePassword)

			usersGroup := api.Group("/users", requireAuth)
			usersGroup.POST("/me/email", sameOrigin, authRateLimit, deps.AuthHandler.ChangeEmail)
			usersGroup.POST("/me/nickname", middleware.RequireVerifiedEmail, sameOrigin, authRateLimit, deps.AuthHandler.Nickname)
			if f := deps.Feedback; f != nil {
				feedback := api.Group("/feedback", requireAuth, middleware.RequireVerifiedEmail)
				feedback.POST("", sameOrigin, middleware.RateLimit(deps.RateLimiter, "feedback", 5, time.Hour), f.Create)
				feedback.GET("", f.Read)
				feedback.GET("/:id", f.Read)
			}
			usersGroup.GET("/me", deps.AuthHandler.Me)
			usersGroup.GET("/me/quota", middleware.RequireVerifiedEmail, deps.AuthHandler.MeQuota)
			usersGroup.DELETE("/me", sameOrigin, deps.AuthHandler.DeleteMe)
		}
	}

}
