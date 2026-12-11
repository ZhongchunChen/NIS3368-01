package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "server exited with error: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	cfg, err := config.Load()
	if err != nil {
		return fmt.Errorf("load config: %w", err)
	}

	time.Local = cfg.Location

	log, err := config.NewLogger(cfg)
	if err != nil {
		return fmt.Errorf("init logger: %w", err)
	}
	defer func() {
		_ = log.Sync()
	}()

	db, err := repository.OpenMySQL(context.Background(), cfg, log)
	if err != nil {
		return fmt.Errorf("init mysql: %w", err)
	}
	defer func() {
		if closeErr := repository.CloseMySQL(db); closeErr != nil {
			log.Warn("failed to close mysql pool cleanly", zap.Error(closeErr))
		}
	}()

	redisClient, err := repository.OpenRedis(context.Background(), cfg.Redis, log)
	if err != nil {
		return fmt.Errorf("init redis: %w", err)
	}
	defer func() {
		if closeErr := repository.CloseRedis(redisClient); closeErr != nil {
			log.Warn("failed to close redis client cleanly", zap.Error(closeErr))
		}
	}()

	snapshotRepo := repository.NewSnapshotRepository(db)
	schoolRepo := repository.NewSchoolRepository(db)
	facultyRepo := repository.NewFacultyRepository(db)
	publicationRepo := repository.NewPublicationRepository(db)
	userRepo := repository.NewUserRepository(db)
	authStateStore := repository.NewRedisAuthStateStore(redisClient)

	jwtMgr, err := service.NewJWTManager(cfg.JWT.Secret, cfg.JWT.Issuer, cfg.JWT.AccessTTL)
	if err != nil {
		return fmt.Errorf("init jwt manager: %w", err)
	}

	snapshotSvc := service.NewSnapshotService(snapshotRepo)
	schoolSvc := service.NewSchoolService(snapshotSvc, schoolRepo)
	facultySvc := service.NewFacultyService(snapshotSvc, schoolRepo, facultyRepo)
	rankingSvc := service.NewRankingService(snapshotSvc, publicationRepo, facultyRepo)
	publicationSvc := service.NewPublicationService(snapshotSvc, publicationRepo)
	matchSvc := service.NewMatchService(snapshotSvc, publicationRepo, facultyRepo)
	draftSvc := service.NewDraftService(snapshotSvc, facultyRepo)
	authSvc := service.NewAuthService(userRepo, authStateStore, jwtMgr, cfg.Location, log)

	router := newRouter(cfg, log, RouterDeps{
		ReadyChecks: map[string]handler.CheckFunc{
			"mysql": repository.PingMySQL(db),
			"redis": repository.PingRedis(redisClient),
		},
		SnapshotDateFn:     snapshotSvc.LatestSnapshotDate,
		Authenticator:      authSvc,
		FilterHandler:      handler.NewFilterHandler(schoolSvc),
		SchoolHandler:      handler.NewSchoolHandler(snapshotSvc, schoolSvc),
		AdvisorHandler:     handler.NewAdvisorHandler(facultySvc),
		RankingHandler:     handler.NewRankingHandler(rankingSvc),
		PublicationHandler: handler.NewPublicationHandler(publicationSvc),
		GenerationHandler:  handler.NewGenerationHandler(matchSvc, draftSvc, cfg.Security.MaxJSONBodyBytes),
		AuthHandler:        handler.NewAuthHandler(authSvc, cfg.Security.MaxJSONBodyBytes),
	})

	srv := &http.Server{
		Addr:              cfg.Server.Addr(),
		Handler:           router,
		ReadHeaderTimeout: cfg.Server.ReadHeaderTimeout,
		ReadTimeout:       cfg.Server.ReadTimeout,
		WriteTimeout:      cfg.Server.WriteTimeout,
		IdleTimeout:       cfg.Server.IdleTimeout,
	}

	errCh := make(chan error, 1)
	go func() {
		log.Info("starting backend server",
			zap.String("addr", srv.Addr),
			zap.String("env", cfg.AppEnv),
			zap.String("timezone", cfg.Timezone),
		)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
		}
		close(errCh)
	}()

	sigCtx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	select {
	case err := <-errCh:
		if err != nil {
			return fmt.Errorf("listen and serve: %w", err)
		}
		return nil
	case <-sigCtx.Done():
		log.Info("shutdown signal received, draining connections",
			zap.Duration("timeout", cfg.Server.ShutdownTimeout),
		)
		shutdownCtx, cancel := context.WithTimeout(context.Background(), cfg.Server.ShutdownTimeout)
		defer cancel()

		if err := srv.Shutdown(shutdownCtx); err != nil {
			return fmt.Errorf("graceful shutdown: %w", err)
		}
		log.Info("backend server stopped cleanly")
		return nil
	}
}
