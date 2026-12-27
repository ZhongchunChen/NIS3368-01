package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/go-sql-driver/mysql"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/ops"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

func main() {
	telemetry.ConfigureLogs("admin")
	key, err := mailer.Cipher(private.Required("ADMIN_KEY"))
	if err != nil {
		log.Fatal(err)
	}
	s := ops.Server{DB: private.DB("ADMIN_DSN"), Key: key}
	if len(os.Args) > 1 {
		if len(os.Args) != 5 || (os.Args[1] != "create" && os.Args[1] != "recover") {
			log.Fatal("admin create|recover NAME ROLE REASON (password on stdin)")
		}
		input := bufio.NewScanner(os.Stdin)
		if !input.Scan() {
			log.Fatal("password required")
		}
		seed, codes, err := s.Provision(os.Args[2], os.Args[3], input.Text(), os.Args[4], os.Args[1] == "recover")
		if err != nil {
			log.Fatal("provisioning failed: ", provisionFailure(err))
		}
		fmt.Printf("TOTP secret: %s\nOne-time recovery codes:\n%s\n", seed, strings.Join(codes, "\n"))
		return
	}
	s.Origin = private.Origin("ADMIN_PUBLIC_ORIGIN").String()
	s.Sessions = private.Redis("ADMIN_REDIS_URL")
	s.Revocations = private.Redis("REVOCATION_REDIS_URL")
	if os.Getenv("ADMIN_QUOTA_REDIS_URL") != "" {
		// Separate read-only identity. Do not broaden the revocation ACL.
		reader := private.Redis("ADMIN_QUOTA_REDIS_URL")
		defer reader.Close()
		loc, err := time.LoadLocation("Asia/Shanghai")
		if err != nil {
			log.Fatal("timezone unavailable")
		}
		s.Quota = service.NewQuotaService(repository.NewRedisQuotaStore(reader), loc,
			dailyLimit("AI_QUOTA_TIER1_DAILY"), dailyLimit("AI_QUOTA_TIER2_DAILY"))
	}
	s.Queue, err = mailer.Load()
	if err != nil {
		log.Fatal(err)
	}
	s.Catalog = &discipline.Store{DB: s.DB, Enabled: discipline.IDs(), Raw: true}
	addr := os.Getenv("ADMIN_LISTEN")
	if addr == "" {
		addr = ":8080"
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	s.Traffic = &telemetry.Counter{}
	go s.Traffic.Run(ctx, s.DB, "admin")
	srv := http.Server{Addr: addr, Handler: &s, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 30 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16384}
	stopped := make(chan struct{})
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdown)
		s.Traffic.Flush(shutdown, s.DB, "admin")
		close(stopped)
	}()
	if err := srv.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
	<-stopped
}

func dailyLimit(name string) int {
	if os.Getenv(name) == "" {
		return 0 // Use the same defaults as the main service.
	}
	n, err := strconv.Atoi(os.Getenv(name))
	if err != nil || n < 1 {
		log.Fatalf("invalid %s", name)
	}
	return n
}

// Never log raw database errors, which can include submitted values.
func provisionFailure(err error) string {
	var validation ops.ProvisionError
	var dbErr *mysql.MySQLError
	switch {
	case errors.As(err, &validation):
		return validation.Error()
	case errors.As(err, &dbErr):
		switch dbErr.Number {
		case 1062:
			return "MySQL 1062 duplicate entry: check whether the administrator already exists"
		case 1142, 1143:
			return fmt.Sprintf("MySQL %d: check jl_admin grants on jl_management", dbErr.Number)
		case 1146:
			return "MySQL 1146: missing table, check database/mail_admin.sql"
		}
		return fmt.Sprintf("MySQL error %d", dbErr.Number)
	default:
		return "internal error"
	}
}
