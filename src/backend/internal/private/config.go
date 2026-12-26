// Package private loads only the credentials of the requested service.
package private

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net"
	"net/url"
	"os"
	"syscall"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/go-sql-driver/mysql"
	"github.com/redis/go-redis/v9"
	"gorm.io/gorm"
)

func Required(name string) string {
	v := os.Getenv(name)
	if v == "" {
		log.Fatalf("missing %s", name)
	}
	return v
}
func Local() bool { return os.Getenv("LOCAL_ONLY") == "true" && os.Getenv("APP_ENV") != "production" }
func Origin(name string) *url.URL {
	v := Required(name)
	u, err := url.Parse(v)
	if err != nil || u.Hostname() == "" || u.User != nil || v != u.Scheme+"://"+u.Host || (u.Scheme != "https" && !(Local() && u.Scheme == "http" && name == "APP_PUBLIC_ORIGIN")) {
		log.Fatalf("invalid %s", name)
	}
	return u
}
func DB(name string) *gorm.DB {
	dsn := Required(name)
	cfg, err := mysql.ParseDSN(dsn)
	if err != nil || (!Local() && cfg.TLSConfig != "true") {
		log.Fatal("invalid MySQL DSN or missing tls=true")
	}
	loc, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		log.Fatal("timezone unavailable")
	}
	db, err := repository.OpenMySQL(context.Background(), config.Config{Location: loc, AppEnv: "production", MySQL: config.MySQLConfig{DSN: dsn}}, nil)
	if err != nil {
		log.Fatalf("MySQL unavailable (%s): %s", name, mysqlFailure(err))
	}
	return db
}
func Redis(name string) *redis.Client {
	opts, err := redis.ParseURL(Required(name))
	if err != nil || (!Local() && (opts.TLSConfig == nil || opts.TLSConfig.InsecureSkipVerify)) {
		log.Fatal("invalid Redis URL or missing verified TLS")
	}
	opts.MaxRetries = -1
	opts.DialTimeout = time.Second
	opts.ReadTimeout = time.Second
	opts.WriteTimeout = time.Second
	return redis.NewClient(opts)
}

// Report only known categories and server codes. Raw errors may contain credentials.
func mysqlFailure(err error) string {
	var dbErr *mysql.MySQLError
	var dnsErr *net.DNSError
	var netErr net.Error
	switch {
	case errors.As(err, &dbErr):
		switch dbErr.Number {
		case 1045:
			return "1045 access denied: check login, password and allowed host"
		case 1044:
			return "1044 database access denied: check grants and default role"
		case 1049:
			return "1049 unknown database"
		}
		return fmt.Sprintf("server error %d", dbErr.Number)
	case errors.As(err, &dnsErr):
		return "DNS lookup failed: check service name and network"
	case errors.Is(err, syscall.ECONNREFUSED):
		return "connection refused"
	case errors.As(err, &netErr) && netErr.Timeout():
		return "connection timed out"
	default:
		return "connection setup failed"
	}
}
