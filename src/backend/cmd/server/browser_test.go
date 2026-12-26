//go:build integration

package main

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/go-sql-driver/mysql"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/ops"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
)

// This test creates an operator and sends messages to a disposable Mailpit.
// Refuse live service logins and non-local endpoints before opening any connection.
func requireBrowserFixtures(t *testing.T) {
	t.Helper()
	if os.Getenv("OPS_DISPOSABLE") != "1" || os.Getenv("JL_BROWSER_TEST") != "1" {
		t.Skip("requires disposable browser fixtures")
	}
	if !private.Local() {
		t.Fatal("browser tests require LOCAL_ONLY=true")
	}
	loopback := func(addr string) bool {
		host, _, err := net.SplitHostPort(addr)
		return err == nil && host == "127.0.0.1"
	}
	for name, user := range map[string]string{"TEST_APP_DSN": "app_test", "ADMIN_DSN": "admin_test", "MAIL_DSN": "mail_test"} {
		cfg, err := mysql.ParseDSN(os.Getenv(name))
		if err != nil || cfg.User != user || cfg.Net != "tcp" || !loopback(cfg.Addr) || cfg.DBName != "jiaoliu" {
			t.Fatalf("requires disposable loopback database for %s", name)
		}
	}
	for _, name := range []string{"TEST_REDIS_ADDR", "TEST_MAILPIT"} {
		if !loopback(os.Getenv(name)) {
			t.Fatalf("requires loopback %s", name)
		}
	}
	for name, scheme := range map[string]string{"ADMIN_REDIS_URL": "redis", "REVOCATION_REDIS_URL": "redis", "TEST_MAILPIT_HTTP": "http"} {
		u, err := url.Parse(os.Getenv(name))
		if err != nil || u.Scheme != scheme || !loopback(u.Host) {
			t.Fatalf("requires loopback %s", name)
		}
	}
}

func TestAccountAdminBrowser(t *testing.T) {
	requireBrowserFixtures(t)
	const root = "../../../"
	q := offlineAccountFixtures(t)
	appMux, opsMux := http.NewServeMux(), http.NewServeMux()
	app, admin := httptest.NewUnstartedServer(appMux), httptest.NewUnstartedServer(opsMux)
	appOrigin := "http://" + app.Listener.Addr().String()
	opsOrigin := "https://" + strings.Replace(admin.Listener.Addr().String(), "127.0.0.1", "ops.localhost", 1)
	settings := map[string]string{
		"APP_ENV": "test", "APP_PUBLIC_ORIGIN": appOrigin, "LEGACY_API_ENABLED": "false",
		"REDIS_ADDR": os.Getenv("TEST_REDIS_ADDR"), "REDIS_PASSWORD": os.Getenv("TEST_REDIS_PASSWORD"),
	}
	cfg, err := config.LoadFromEnv(func(name string) (string, bool) { v, ok := settings[name]; return v, ok })
	if err != nil {
		t.Fatal(err)
	}
	db, staffDB, mailDB := private.DB("TEST_APP_DSN"), private.DB("ADMIN_DSN"), private.DB("MAIL_DSN")
	defer repository.CloseMySQL(db)
	defer repository.CloseMySQL(staffDB)
	defer repository.CloseMySQL(mailDB)
	cache, err := repository.OpenRedis(t.Context(), cfg.Redis, zap.NewNop())
	if err != nil {
		t.Fatal(err)
	}
	defer cache.Close()
	jwt, err := service.NewJWTManager(cfg.JWT.Secret, cfg.JWT.Issuer, cfg.JWT.AccessTTL)
	if err != nil {
		t.Fatal(err)
	}
	users := repository.NewUserRepository(db)
	users.Queue = q
	auth := service.NewAuthService(users, repository.NewRedisAuthStateStore(cache), jwt, cfg.Location, zap.NewNop())
	quota := service.NewQuotaService(repository.NewRedisQuotaStore(cache), cfg.Location, cfg.Quota.Tier1Daily, cfg.Quota.Tier2Daily)
	// Exercise account functionality with a real, empty faculty catalog.
	appMux.Handle("/api/", newRouter(cfg, zap.NewNop(), RouterDeps{
		Authenticator: auth, RateLimiter: repository.NewRedisRateLimiter(cache),
		AuthHandler: handler.NewAuthHandler(auth, cfg.Security.MaxJSONBodyBytes).WithQuotaService(quota),
		Feedback:    &handler.Feedback{DB: db},
		V2: &handler.V2{Source: &discipline.Store{DB: db, Enabled: []string{discipline.Bio}}, Redis: cache,
			Generation: handler.NewGenerationHandler(nil, nil, cfg.Security.MaxJSONBodyBytes).WithQuotaService(quota, auth, zap.NewNop())},
	}))
	appMux.Handle("/", http.FileServer(http.Dir(root+"frontend/public")))
	app.Start()
	defer app.Close()

	staff := &ops.Server{DB: staffDB, Key: q.Keys["fixture"], Origin: opsOrigin, Queue: q,
		Sessions: private.Redis("ADMIN_REDIS_URL"), Revocations: private.Redis("REVOCATION_REDIS_URL"),
		Catalog: &discipline.Store{DB: staffDB, Enabled: discipline.IDs(), Raw: true, AllowFixtures: true}}
	defer staff.Sessions.Close()
	defer staff.Revocations.Close()
	name, password := mailer.Random(10), mailer.Random(16)
	_, codes, err := staff.Provision(name, "owner", password, "browser fixture", false)
	if err != nil {
		t.Fatal(err)
	}
	opsMux.Handle("/ops/", staff)
	opsMux.HandleFunc("/assets/logo.svg", func(w http.ResponseWriter, r *http.Request) {
		http.ServeFile(w, r, root+"frontend/public/assets/logo.svg")
	})
	// Apply the same CSP as the gateway, whose rendered config is checked in preflight.
	template, err := os.ReadFile(root + "nginx/admin.conf")
	_, rest, found := strings.Cut(string(template), `add_header Content-Security-Policy "`)
	csp, _, closed := strings.Cut(rest, `" always;`)
	if err != nil || !found || !closed {
		t.Fatal("admin CSP not found")
	}
	files := http.FileServer(http.Dir(root + "admin/public"))
	opsMux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Security-Policy", csp)
		files.ServeHTTP(w, r)
	})
	admin.StartTLS()
	defer admin.Close()

	worker := mailer.Worker{DB: mailDB, Queue: q, Origin: appOrigin, Domain: "example.test",
		Notify: "notify@example.test", Support: "support@example.test",
		Provider: mailer.SMTP{Addr: os.Getenv("TEST_MAILPIT"), Local: true}}
	ctx, cancel := context.WithTimeout(t.Context(), 90*time.Second)
	done := make(chan struct{})
	go func() { defer close(done); worker.Run(ctx) }()
	defer func() { cancel(); <-done }()
	cmd := exec.CommandContext(ctx, "node", "--test", root+"admin/smoke.cjs")
	// Do not forward DB or Redis credentials to the browser.
	cmd.Env = []string{
		"PATH=" + os.Getenv("PATH"), "HOME=" + os.Getenv("HOME"), "NODE_PATH=" + os.Getenv("NODE_PATH"),
		"CHROME_BIN=" + os.Getenv("CHROME_BIN"), "OPS_DISPOSABLE=1", "APP_PUBLIC_ORIGIN=" + appOrigin,
		"ADMIN_PUBLIC_ORIGIN=" + opsOrigin, "TEST_MAILPIT_HTTP=" + os.Getenv("TEST_MAILPIT_HTTP"),
		"TEST_OPERATOR=" + name, "TEST_OPERATOR_PASSWORD=" + password, "TEST_OPERATOR_CODE=" + codes[0],
		"TEST_REGISTER_CAPTCHA=test-response", "TEST_LOGIN_CAPTCHA=test-response",
	}
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	if err := cmd.Run(); err != nil {
		t.Fatal(err)
	}
}
