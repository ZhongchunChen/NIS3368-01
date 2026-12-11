package main

import (
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

func newRouter(cfg config.Config, log *zap.Logger, readyChecks map[string]handler.CheckFunc, snapshotDate handler.SnapshotDateFunc) *gin.Engine {
	if cfg.AppEnv == "production" {
		gin.SetMode(gin.ReleaseMode)
	} else if cfg.AppEnv == "test" {
		gin.SetMode(gin.TestMode)
	}

	r := gin.New()
	r.HandleMethodNotAllowed = true

	r.Use(middleware.RequestID())
	r.Use(middleware.SecurityHeaders())
	r.Use(middleware.Logger(log))
	r.Use(middleware.Recovery(log))
	r.Use(middleware.HostAllowlist(cfg.Security.AllowedHosts))

	healthHandler := handler.NewHealthHandler(cfg.Location, readyChecks, snapshotDate)
	r.GET("/healthz", healthHandler.Healthz)
	r.GET("/readyz", healthHandler.Readyz)

	apiV1 := r.Group("/api/v1")
	apiV1.GET("/health", healthHandler.APIHealth)

	r.NoMethod(func(c *gin.Context) {
		response.MethodNotAllowed(c, "method not allowed")
	})
	r.NoRoute(func(c *gin.Context) {
		response.NotFound(c, response.CodeNotFound, "route not found")
	})

	return r
}
