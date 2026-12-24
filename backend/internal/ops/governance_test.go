package ops

import (
	"errors"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
)

func TestQualityUsesRawAppointments(t *testing.T) {
	for _, role := range []string{"support", "accounts", "audit", "ops"} {
		if allowed(role, "advisors") {
			t.Fatal(role)
		}
	}
	for _, role := range []string{"data", "owner"} {
		if !allowed(role, "advisors") || !allowed(role, "quality") {
			t.Fatal(role)
		}
	}
	url := "https://example.edu/p"
	c := &d.Catalog{Date: "2026-12-01", ByID: map[string]*d.Entry{}}
	for i := range 6 {
		e := d.Entry{ID: string(rune('a' + i)), Discipline: "cs", School: "test", PersonID: "same"}
		e.Advisor.OfficialProfile = &url
		e.Advisor.Directions = model.FallbackDirections
		c.Entries = append(c.Entries, e)
	}
	prior := map[string]map[string]int{"cs": {"test": 8, "gone": 1}}
	report := assess(c, nil, prior, time.Date(2026, 12, 24, 0, 0, 0, 0, time.UTC))
	alerts := map[string]int{}
	for _, a := range report.Alerts {
		alerts[a.Code]++
	}
	if len(report.Totals) != 4 || report.Totals[0].Research != 0 || *report.Totals[0].Previous != 9 || alerts["stale"] != 1 ||
		alerts["no_snapshot"] != 3 || alerts["roster_loss"] != 2 || alerts["low_research"] != 1 || alerts["duplicate_profile"] != 0 {
		t.Fatal(report)
	}
}

func TestGovernanceRestrictedRoles(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires disposable MySQL with seed data")
	}
	db := private.DB("ADMIN_DSN")
	app := private.DB("TEST_APP_DSN")
	s := Server{DB: db, Catalog: &d.Store{DB: db, AllowFixtures: true, Enabled: []string{"cs"}, Raw: true}}
	v := session{Name: "test", Role: "data"}
	get := func(path, params string) any {
		t.Helper()
		out, err := s.read(db, v, path, httptest.NewRequest("GET", "/?"+params, nil))
		if err != nil {
			t.Fatal(path, err)
		}
		return out
	}
	q := get("quality", "").(qualityReport)
	if q.Totals[0].Total != 3 {
		t.Fatal(q)
	}
	for _, item := range q.Alerts {
		if item.Code == "history_unavailable" {
			t.Fatal(item)
		}
	}
	id := "cs__stanford-alice-chen"
	detail := get("advisors", "id="+id).(data)
	field := detail["fields"].([]reviewField)[0]
	edit := change{Action: "set", Field: field.Field, Source: field.Source, SourceVersion: detail["version"].(string), Revision: field.Revision, Value: "Revised Name", Target: id, Reason: "test", Evidence: "https://example.test/people"}
	if edit.Field != "name" || edit.Source != "Alice Chen" {
		t.Fatal(field)
	}
	revise := func(in change) error {
		_, _, err := s.reviseAdvisor(db, v, in)
		return err
	}
	wrong := edit
	wrong.Source = "outdated"
	if err := revise(wrong); !errors.Is(err, staleReview) {
		t.Fatal("different source", err)
	}
	if err := revise(edit); err != nil {
		t.Fatal(err)
	}
	if !errors.Is(revise(edit), staleReview) {
		t.Fatal("accepted duplicate revision")
	}
	current := func() string {
		d, err := (&d.Store{DB: app, Enabled: []string{"cs"}, AllowFixtures: true}).Load(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		return d.ByID[id].Advisor.Name
	}
	if current() != edit.Value {
		t.Fatal("overlay missing")
	}
	if db.Exec("UPDATE advisor_revisions SET reason='tampered' WHERE 1=0").Error == nil ||
		app.Exec("SELECT reason FROM advisor_revisions LIMIT 1").Error == nil {
		t.Fatal("excess privileges")
	}
	if get("advisors", "state=active&q=Revised").(data)["total"] != 1 {
		t.Fatal("cannot find corrected name")
	}
	edit.Revision++
	edit.Action = "release"
	if err := revise(edit); err != nil {
		t.Fatal(err)
	}
	if current() != field.Source {
		t.Fatal("source was not restored")
	}
}
