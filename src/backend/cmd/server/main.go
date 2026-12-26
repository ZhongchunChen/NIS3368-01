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

	"github.com/go-sql-driver/mysql"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

func main() {
	telemetry.ConfigureLogs("backend")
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

	if cfg.AppEnv == "production" {
		if os.Getenv("APP_PUBLIC_ORIGIN") == "" {
			return errors.New("APP_PUBLIC_ORIGIN required in production")
		}
		dsn, err := mysql.ParseDSN(cfg.MySQL.DSN)
		if err != nil || dsn.TLSConfig != "true" || !cfg.Redis.TLS {
			return errors.New("production requires verified MySQL and Redis TLS")
		}
	}
	registry := recommendation.Registered()
	if err := registry.Validate(); err != nil {
		return err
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
	if os.Getenv("MAIL_KEYS") != "" || cfg.AppEnv == "production" {
		userRepo.Queue, err = mailer.Load()
		if err != nil {
			return err
		}
	} else {
		log.Warn("MAIL_KEYS missing; development email delivery disabled")
	}
	authStateStore := repository.NewRedisAuthStateStore(redisClient)
	rateLimiter := repository.NewRedisRateLimiter(redisClient)
	quotaStore := repository.NewRedisQuotaStore(redisClient)
	resultRedis := repository.ResultCache(redisClient, cfg.ResultRedis)
	if resultRedis != redisClient {
		defer resultRedis.Close()
	}
	queryCache := repository.NewRedisQueryCache(resultRedis)

	jwtMgr, err := service.NewJWTManager(cfg.JWT.Secret, cfg.JWT.Issuer, cfg.JWT.AccessTTL)
	if err != nil {
		return fmt.Errorf("init jwt manager: %w", err)
	}

	var traffic, aiTraffic telemetry.Counter
	aiClient := service.NewBoundedHTTPAIClient(cfg.AI.ServiceURL, cfg.AI.InternalToken, cfg.AI.Timeout, cfg.AI.MaxInFlight)

	if client, ok := aiClient.(*service.HTTPAIClient); ok {
		client.Traffic = &aiTraffic
	}
	snapshotSvc := service.NewSnapshotService(snapshotRepo)
	schoolSvc := service.NewSchoolService(snapshotSvc, schoolRepo).WithCache(queryCache, cfg.Cache.QueryTTL)
	facultySvc := service.NewFacultyService(snapshotSvc, schoolRepo, facultyRepo).WithCache(queryCache, cfg.Cache.QueryTTL)
	rankingSvc := service.NewRankingService(snapshotSvc, publicationRepo, facultyRepo).WithCache(queryCache, cfg.Cache.QueryTTL)
	publicationSvc := service.NewPublicationService(snapshotSvc, publicationRepo)
	matchSvc := service.NewMatchService(snapshotSvc, publicationRepo, facultyRepo).WithAIClient(aiClient, log)
	draftSvc := service.NewDraftService(snapshotSvc, facultyRepo).WithAIClient(aiClient, log)
	authSvc := service.NewAuthService(userRepo, authStateStore, jwtMgr, cfg.Location, log)
	quotaSvc := service.NewQuotaService(quotaStore, cfg.Location, cfg.Quota.Tier1Daily, cfg.Quota.Tier2Daily)
	accounts := handler.NewAuthHandler(authSvc, cfg.Security.MaxJSONBodyBytes).WithQuotaService(quotaSvc)
	switch os.Getenv("CAPTCHA_PROVIDER") {
	case "image":
		accounts.WithImageCaptcha(redisClient)
	case "", "recaptcha":
	default:
		return errors.New("invalid CAPTCHA_PROVIDER")
	}

	generation := handler.NewGenerationHandler(matchSvc, draftSvc, cfg.Security.MaxJSONBodyBytes).WithQuotaService(quotaSvc, authSvc, log)
	generation.Releases = &discipline.Store{DB: db, Enabled: cfg.V2Disciplines, AllowFixtures: cfg.AppEnv == "test"}
	retrieval, _ := aiClient.(handler.Retrieval)
	metrics := observation{redis: repository.PingRedis(redisClient)}
	router := newRouter(cfg, log, RouterDeps{
		Traffic:  &traffic,
		Feedback: &handler.Feedback{DB: db},
		ReadyChecks: map[string]handler.CheckFunc{
			"mysql": repository.PingMySQL(db),
			"redis": repository.PingRedis(redisClient),
		},
		SnapshotDateFn:     snapshotSvc.LatestSnapshotDate,
		Authenticator:      authSvc,
		RateLimiter:        rateLimiter,
		FilterHandler:      handler.NewFilterHandler(schoolSvc),
		SchoolHandler:      handler.NewSchoolHandler(snapshotSvc, schoolSvc),
		AdvisorHandler:     handler.NewAdvisorHandler(facultySvc),
		RankingHandler:     handler.NewRankingHandler(rankingSvc),
		PublicationHandler: handler.NewPublicationHandler(publicationSvc),
		GenerationHandler:  generation,
		V2:                 &handler.V2{Observe: metrics.record, Registry: registry, Source: generation.Releases, Redis: resultRedis, Generation: generation, AI: retrieval, Production: cfg.AppEnv == "production"},
		AuthHandler:        accounts,
	})

	srv := &http.Server{
		Addr:              cfg.Server.Addr(),
		Handler:           router,
		MaxHeaderBytes:    32 << 10,
		ReadHeaderTimeout: cfg.Server.ReadHeaderTimeout,
		ReadTimeout:       cfg.Server.ReadTimeout,
		WriteTimeout:      cfg.Server.WriteTimeout,
		IdleTimeout:       cfg.Server.IdleTimeout,
	}

	errCh := make(chan error, 1)
	go func() {
		log.Info("starting backend server",
			zap.String("service", "backend"),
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
	go metrics.run(sigCtx, db, cfg.AI.ServiceURL)
	go traffic.Run(sigCtx, db, "backend")
	go aiTraffic.Run(sigCtx, db, "ai")

	select {
	case err := <-errCh:
		if err != nil {
			return fmt.Errorf("listen and serve: %w", err)
		}
		return nil
	case <-sigCtx.Done():
		log.Info("shutdown signal received, draining connections",
			zap.String("service", "backend"),
			zap.Duration("timeout", cfg.Server.ShutdownTimeout),
		)
		shutdownCtx, cancel := context.WithTimeout(context.Background(), cfg.Server.ShutdownTimeout)
		defer cancel()

		if err := srv.Shutdown(shutdownCtx); err != nil {
			return fmt.Errorf("graceful shutdown: %w", err)
		}
		traffic.Flush(shutdownCtx, db, "backend")
		aiTraffic.Flush(shutdownCtx, db, "ai")
		log.Info("backend server stopped cleanly", zap.String("service", "backend"))
		return nil
	}
}
