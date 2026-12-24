package main

import (
	"bufio"
	"fmt"
	"log"
	"net/http"
	"os"
	"strings"
	"time"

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
			log.Fatal("provisioning failed")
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
