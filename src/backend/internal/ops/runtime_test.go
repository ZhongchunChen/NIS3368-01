package ops

import (
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

func TestLatencyBounds(t *testing.T) {
	for _, v := range []struct {
		count int64
		want  string
	}{{0, "—"}, {19, "≤ 100 ms"}, {20, "≤ 100 ms"}, {21, "≤ 500 ms"}} {
		sample := traffic{Requests: v.count, LE100: min(19, v.count), LE500: v.count}
		if got := sample.latencyBound(); got != v.want {
			t.Fatal(v, got)
		}
	}
	for _, r := range []string{"support", "accounts", "data", "audit"} {
		if allowed(r, "runtime") {
			t.Fatal(r)
		}
	}
}

func TestMonitorAggregation(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires disposable database")
	}
	ctx := t.Context()
	s := Server{DB: private.DB("ADMIN_DSN"), Sessions: private.Redis("ADMIN_REDIS_URL"), Revocations: private.Redis("REVOCATION_REDIS_URL")}
	defer s.Sessions.Close()
	defer s.Revocations.Close()
	var c telemetry.Counter
	db := private.DB("TEST_APP_DSN")
	for _, status := range []int{200, 404, 502} {
		c.Record(status, 185*time.Millisecond)
		c.Flush(ctx, db, "backend")
	}
	c.Record(200, time.Millisecond)
	c.Flush(ctx, s.DB, "admin")
	out, err := s.runtime(s.DB, httptest.NewRequest("GET", "/", nil))
	if err != nil {
		t.Fatal(err)
	}
	var found int
	for _, r := range out.(data)["services"].([]traffic) {
		if r.Service == "backend" && r.Requests >= 3 && r.ClientErrors >= 1 && r.ServerErrors >= 1 {
			found++
		}
		if r.Service == "admin" && r.Requests > 0 {
			found++
		}
	}
	if found != 2 {
		t.Fatal(out)
	}
}
