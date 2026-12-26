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
		if !allowed(role, "advisors") || !allowed(role, "quality") || !allowed(role, "campus") {
			t.Fatal(role)
		}
	}
	if !allowed("ops", "campus") {
		t.Fatal("ops should access campus domains")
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
	if len(report.Scores) != 4 || report.Scores[0].Discipline != "cs" || report.Scores[0].Grade == "N/A" || report.Overall.ActiveDisciplines != 1 {
		t.Fatalf("unexpected quality scores: %+v %+v", report.Overall, report.Scores)
	}
}

func TestQualityAggregatesAnomaliesAndGovernanceUplift(t *testing.T) {
	sharedURL := "https://cs.mit.edu/shared"
	c := &d.Catalog{Date: "2026-12-23", ByID: map[string]*d.Entry{}}
	for i, name := range []string{"Ada Lovelace", "Ada Lovelace", "Grace Hopper"} {
		id := "cs__p" + string(rune('1'+i))
		e := d.Entry{
			ID:         id,
			Discipline: "cs",
			School:     "mit",
			Advisor: model.AdvisorDTO{
				ID:              "p" + string(rune('1'+i)),
				Name:            name,
				School:          "MIT",
				Directions:      model.FallbackDirections,
				OfficialProfile: &sharedURL,
				Papers:          []model.AdvisorPaperDTO{{Title: "Future Paper", Year: 2099}},
				CitationSources: []model.CitationSourceDTO{
					{Provider: "Google Scholar", Total: 5000},
					{Provider: "OpenAlex", Total: 100},
				},
			},
		}
		c.Entries = append(c.Entries, e)
	}
	for i := range c.Entries {
		c.ByID[c.Entries[i].ID] = &c.Entries[i]
	}

	edits := []d.Revision{
		{AppointmentID: "cs__p1", FieldName: "directions", Revision: 1, SchoolKey: "mit", BaseValue: "", ManualValue: "Distributed Systems", Decision: "set"},
		{AppointmentID: "cs__p2", FieldName: "title", Revision: 1, SchoolKey: "mit", BaseValue: "Assistant Prof", ManualValue: "Associate Prof", Decision: "set"},
		{AppointmentID: "cs__missing", FieldName: "name", Revision: 1, SchoolKey: "mit", BaseValue: "Old", ManualValue: "New", Decision: "set"},
	}
	prior := map[string]map[string]int{"cs": {"mit": 10}} // Wait: test surge with prev=10 and 15 entries if needed, here 3 vs 10 is roster_loss
	_ = prior
	surgePrior := map[string]map[string]int{"bio": {"stanford": 10}}
	for i := range 16 {
		id := "bio__s" + string(rune('a'+i))
		e := d.Entry{ID: id, Discipline: d.Bio, School: "stanford", Title: "Professor", Advisor: model.AdvisorDTO{ID: id, Name: "Bio " + id, Directions: "Genomics"}}
		c.Entries = append(c.Entries, e)
	}
	for i := range c.Entries {
		c.ByID[c.Entries[i].ID] = &c.Entries[i]
	}

	now := time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)
	report := assess(c, edits, surgePrior, now)

	// 3 distinct people sharing sharedURL in mit must produce ONE aggregated duplicate_profile alert with Count=3!
	byCode := map[string]anomaly{}
	countsByCode := map[string]int{}
	for _, a := range report.Alerts {
		byCode[a.Code] = a
		countsByCode[a.Code]++
	}
	if countsByCode["duplicate_profile"] != 1 || byCode["duplicate_profile"].Count != 3 || len(byCode["duplicate_profile"].Samples) != 3 {
		t.Fatalf("expected single aggregated duplicate_profile alert for 3 people, got %+v", report.Alerts)
	}
	if countsByCode["duplicate_name"] != 1 || byCode["duplicate_name"].Count != 2 {
		t.Fatalf("expected duplicate_name alert for 2 Ada Lovelace entries, got %+v", byCode["duplicate_name"])
	}
	if countsByCode["publication_year_outlier"] != 1 || byCode["publication_year_outlier"].Count != 3 {
		t.Fatalf("expected publication_year_outlier alert, got %+v", byCode["publication_year_outlier"])
	}
	if countsByCode["citation_discrepancy"] != 1 || byCode["citation_discrepancy"].Count != 3 {
		t.Fatalf("expected citation_discrepancy alert, got %+v", byCode["citation_discrepancy"])
	}
	if countsByCode["revision_conflict"] != 1 || countsByCode["revision_orphan"] != 1 {
		t.Fatalf("expected revision_conflict and revision_orphan alerts, got %+v", report.Alerts)
	}
	if countsByCode["roster_surge"] != 1 || byCode["roster_surge"].Discipline != d.Bio {
		t.Fatalf("expected roster_surge alert on bio/stanford, got %+v", report.Alerts)
	}
	// Governed completeness on CS must exceed raw completeness thanks to manual directions/title revisions!
	csScore := report.Scores[0]
	if csScore.GovernedCompleteness <= csScore.RawCompleteness {
		t.Fatalf("expected governed completeness > raw completeness, got raw=%v gov=%v", csScore.RawCompleteness, csScore.GovernedCompleteness)
	}
}

func TestCampusDomainValidation(t *testing.T) {
	for _, okDomain := range []string{"sjtu.edu.cn", "mit.edu", "cs.stanford.edu", "ox.ac.uk"} {
		if !validCampusDomain(okDomain) {
			t.Errorf("expected valid domain %q", okDomain)
		}
	}
	for _, badDomain := range []string{"", "localhost", "*.edu", "https://mit.edu", "mit.edu:443", "user@mit.edu", "-bad.edu", "bad..edu", ".mit.edu"} {
		if validCampusDomain(badDomain) {
			t.Errorf("expected invalid domain %q", badDomain)
		}
	}
	if !validSchoolLabel("上海交通大学") || validSchoolLabel("") || validSchoolLabel(" LeadingSpace") || validSchoolLabel("Bad\nSchool") {
		t.Fatal("unexpected school label validation result")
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
	if get("advisors", "school=stanford").(data)["total"] == 0 {
		t.Fatal("school filter failed")
	}
	edit.Revision++
	edit.Action = "release"
	if err := revise(edit); err != nil {
		t.Fatal(err)
	}
	if current() != field.Source {
		t.Fatal("source was not restored")
	}

	// Verify campus domain CRUD under restricted jl_admin role
	if _, _, err := s.campusChange(db, change{Action: "upsert", Target: "test-univ.edu", Value: "Test University", Reason: "add campus"}); err != nil {
		t.Fatal("campus upsert:", err)
	}
	domains := get("campus", "q=test-univ.edu").([]data)
	if len(domains) != 1 || domains[0]["school"] != "Test University" {
		t.Fatalf("unexpected campus query result: %+v", domains)
	}
	if _, _, err := s.campusChange(db, change{Action: "delete", Target: "test-univ.edu", Reason: "cleanup"}); err != nil {
		t.Fatal("campus delete:", err)
	}
}
