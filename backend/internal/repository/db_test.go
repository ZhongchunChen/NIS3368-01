package repository

import (
	"context"
	"strings"
	"testing"
	"time"
)

func TestNormalizeMySQLDSN(t *testing.T) {
	loc, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatalf("load location: %v", err)
	}

	normalized, err := NormalizeMySQLDSN("jiaoliu:mock-password@tcp(127.0.0.1:3307)/jiaoliu", loc)
	if err != nil {
		t.Fatalf("NormalizeMySQLDSN failed: %v", err)
	}

	for _, want := range []string{
		"parseTime=true",
		"charset=utf8mb4",
		"loc=Asia%2FShanghai",
		"time_zone=%27%2B08%3A00%27",
	} {
		if !strings.Contains(normalized, want) {
			t.Errorf("normalized DSN = %q, missing %q", normalized, want)
		}
	}
}

func TestNormalizeMySQLDSN_OverwritesConflictingCharsetAndTimezone(t *testing.T) {
	loc, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatalf("load location: %v", err)
	}

	raw := "jiaoliu:mock-password@tcp(127.0.0.1:3307)/jiaoliu?charset=latin1&time_zone=%27UTC%27&parseTime=false&loc=UTC"
	normalized, err := NormalizeMySQLDSN(raw, loc)
	if err != nil {
		t.Fatalf("NormalizeMySQLDSN failed: %v", err)
	}

	for _, want := range []string{
		"parseTime=true",
		"charset=utf8mb4",
		"loc=Asia%2FShanghai",
		"time_zone=%27%2B08%3A00%27",
	} {
		if !strings.Contains(normalized, want) {
			t.Errorf("normalized DSN = %q, expected enforced %q", normalized, want)
		}
	}
	for _, forbidden := range []string{"charset=latin1", "time_zone=%27UTC%27", "parseTime=false", "loc=UTC"} {
		if strings.Contains(normalized, forbidden) {
			t.Errorf("normalized DSN = %q, must overwrite conflicting %q", normalized, forbidden)
		}
	}
}

func TestNormalizeMySQLDSN_InvalidDSN(t *testing.T) {
	if _, err := NormalizeMySQLDSN("://not-a-mysql-dsn", time.UTC); err == nil {
		t.Fatalf("expected error for invalid DSN, got nil")
	}
}

func TestPingMySQL_NilDB(t *testing.T) {
	check := PingMySQL(nil)
	if err := check(context.Background()); err == nil {
		t.Fatalf("expected error when pinging nil DB")
	}
}

func TestPingRedis_NilClient(t *testing.T) {
	check := PingRedis(nil)
	if err := check(context.Background()); err == nil {
		t.Fatalf("expected error when pinging nil Redis client")
	}
}
