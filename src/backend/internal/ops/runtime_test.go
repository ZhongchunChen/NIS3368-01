package ops

import (
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

func TestCollectionHeartbeat(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" || os.Getenv("TEST_MYSQL_DSN") == "" {
		t.Skip("requires disposable MySQL with collection event fixtures")
	}
	tx := private.DB("TEST_MYSQL_DSN").Begin()
	defer tx.Rollback()
	// A pulse from another batch, an old attempt or a finished run must not
	// promote a dead job back to collecting.
	if err := tx.Exec(`INSERT INTO ops_collection_events(discipline_id,batch,phase,scheduled,created_at) VALUES
 ('cs','a','collecting',0,NOW()-INTERVAL 3 HOUR),
 ('cs','a','heartbeat',0,NOW()-INTERVAL 5 MINUTE),
 ('cs','old','heartbeat',0,NOW()),
 ('math','b','collecting',1,NOW()-INTERVAL 3 HOUR),
 ('math','b','heartbeat',1,NOW()),
 ('bio','c','collecting',0,NOW()-INTERVAL 3 HOUR),
 ('bio','c','imported',0,NOW()-INTERVAL 2 HOUR),
 ('bio','c','heartbeat',0,NOW()),
 ('microelectronics','d','collecting',0,NOW()-INTERVAL 1 HOUR)`).Error; err != nil {
		t.Fatal(err)
	}
	current := func(subject, want string) {
		t.Helper()
		items, err := rows(tx, latestCollectionSQL)
		if err != nil {
			t.Fatal(err)
		}
		for _, row := range items {
			if row["discipline_id"] == subject && row["phase"] == want {
				return
			}
		}
		t.Fatalf("wanted %s %s, got %v", subject, want, items)
	}
	current("cs", "collection_interrupted")
	current("math", "collecting")
	current("bio", "imported")
	current("microelectronics", "collection_interrupted")
	if err := tx.Exec("INSERT INTO ops_collection_events(discipline_id,batch,phase,scheduled) VALUES('cs','a','heartbeat',0)").Error; err != nil {
		t.Fatal(err)
	}
	current("cs", "collecting")
	history, err := rows(tx, collectionHistorySQL)
	if err != nil || len(history) < 5 {
		t.Fatal(err, history)
	}
	for _, row := range history {
		if row["phase"] == "heartbeat" {
			t.Fatal("pulse in event history")
		}
	}
}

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
