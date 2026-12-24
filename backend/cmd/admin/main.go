package main

import (
	"bufio"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/ops"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
)

func main() {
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
	s.Queue, err = mailer.Load()
	if err != nil {
		log.Fatal(err)
	}
	s.Catalog = &discipline.Store{DB: s.DB, Enabled: []string{"cs", "math", "microelectronics", "bio"}}
	addr := os.Getenv("ADMIN_LISTEN")
	if addr == "" {
		addr = ":8080"
	}
	srv := http.Server{Addr: addr, Handler: &s, ReadTimeout: 10 * time.Second, WriteTimeout: 30 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16384}
	log.Fatal(srv.ListenAndServe())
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
