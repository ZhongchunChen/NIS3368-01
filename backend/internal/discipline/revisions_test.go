package discipline

import (
	"slices"
	"testing"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

func TestRevisionConflictPolicy(t *testing.T) {
	entry := Entry{ID: "cs__example", Discipline: "cs", School: "mit", Advisor: model.AdvisorDTO{Name: "source"}}
	edit := Revision{AppointmentID: entry.ID, SchoolKey: "mit", FieldName: "name", Revision: 1, BaseValue: "source", ManualValue: "Alex Li", Decision: "set"}
	for _, tc := range []struct{ source, school, decision, state, shown string }{
		{"source", "mit", "set", "active", "Alex Li"},
		{"changed", "mit", "set", "conflict", "Alex Li"},
		{"Alex Li", "mit", "set", "aligned", "Alex Li"},
		{"changed", "mit", "release", "source", "changed"},
		{"changed", "new", "set", "orphan", "changed"},
	} {
		e := entry
		e.School = tc.school
		e.Advisor.Name = tc.source
		edit.Decision = tc.decision
		if got := edit.State(&e); got != tc.state {
			t.Fatalf("got %s want %s", got, tc.state)
		}
		c := Catalog{ByID: map[string]*Entry{e.ID: &e}}
		c.ApplyRevisions([]Revision{edit})
		if e.Advisor.Name != tc.shown || slices.Contains(e.CorrectedFields, "name") != (tc.shown != tc.source) {
			t.Fatal(tc, e)
		}
		if e.Advisor.Name != tc.source && e.Advisor.Initials != "AL" {
			t.Fatal(e)
		}
	}
	if edit.State(nil) != "orphan" {
		t.Fatal("missing source")
	}
}

func TestRevisionFieldSafety(t *testing.T) {
	for _, v := range []struct{ key, value string }{
		{"name", " "}, {"title", "a\nb"}, {"officialProfile", "javascript:alert(1)"},
		{"officialProfile", "https://user@example.edu/"}, {"portraitUrl", "http://example.edu/p.jpg"},
		{"portraitUrl", "https://user@example.edu/p.jpg"}, {"directions", model.FallbackDirections}, {"school", "x"}, {"citations", "500"},
	} {
		if ValidEdit(v.key, v.value) {
			t.Fatal(v)
		}
	}
	portrait := "https://example.edu/old.jpg"
	e := &Entry{ID: "cs__a", Discipline: "cs", School: "a"}
	e.Advisor.Name = "Original"
	e.Advisor.PortraitURL = &portrait
	c := Catalog{ByID: map[string]*Entry{e.ID: e}}
	for field, value := range map[string]string{
		"title": "Professor", "directions": "computer vision",
		"officialProfile": "https://example.edu/", "portraitUrl": "",
	} {
		c.ApplyRevisions([]Revision{{AppointmentID: e.ID, SchoolKey: e.School, FieldName: field, Decision: "set", Revision: 1, ManualValue: value}})
	}
	if !e.Advisor.HasProfile || e.Advisor.PortraitURL != nil || e.Research != "computer vision" || e.Title != "Professor" || len(e.CorrectedFields) != 4 {
		t.Fatal(e)
	}
}
