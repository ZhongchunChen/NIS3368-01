package service

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

func seedGenerationServices() (*MatchService, *DraftService) {
	snapSvc, _, _ := seedTestServices()
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	aliceURL := "https://example.test/stanford/alice"
	paperURL := "https://example.test/papers/acl-2025"

	alice := model.Faculty{
		SnapshotDate:       snapDate,
		FacultyID:          "stanford-alice-chen",
		SchoolKey:          "stanford",
		Name:               "Alice Chen",
		Title:              "Associate Professor",
		OfficialProfileURL: &aliceURL,
	}
	carol := model.Faculty{
		SnapshotDate: snapDate,
		FacultyID:    "mit-carol-wang",
		SchoolKey:    "mit",
		Name:         "Carol Wang",
		Title:        "Research Scientist",
	}

	rStore := &fakeRankingStore{
		rows: []repository.FacultyRankingRow{
			{FacultyWithSchool: repository.FacultyWithSchool{Faculty: alice, SchoolNameEN: "Stanford University"}, TotalSnapshotPubs: 1},
			{FacultyWithSchool: repository.FacultyWithSchool{Faculty: carol, SchoolNameEN: "Massachusetts Institute of Technology"}, TotalSnapshotPubs: 0},
		},
		evidence: map[string][]model.FacultyResearchEvidence{
			"stanford-alice-chen": {
				{EvidenceKind: model.EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Natural language processing"},
			},
			"mit-carol-wang": {
				{EvidenceKind: model.EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Robotics"},
			},
		},
	}

	fStore := &fakeFacultyStore{
		rows: []repository.FacultyWithSchool{
			{Faculty: alice, SchoolNameEN: "Stanford University"},
			{Faculty: carol, SchoolNameEN: "Massachusetts Institute of Technology"},
		},
		hydration: repository.FacultyHydration{
			EvidenceByFaculty:   rStore.evidence,
			AdmissionsByFaculty: map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{
				"stanford-alice-chen": {
					{DBLPKey: "conf/acl/Chen2025", PublicationYear: 2025, Title: "Mock Language Models", Venue: "ACL", URL: &paperURL},
				},
			},
		},
	}

	return NewMatchService(snapSvc, rStore, fStore), NewDraftService(snapSvc, fStore)
}

func TestMatchService(t *testing.T) {
	matchSvc, _ := seedGenerationServices()
	ctx := context.Background()

	t.Run("F19 multi-term match returns related with paper evidence", func(t *testing.T) {
		res, err := matchSvc.MatchProfile(ctx, MatchInput{
			Direction: "natural language processing",
		})
		if err != nil {
			t.Fatalf("MatchProfile: %v", err)
		}
		if res.Mode != MatchModeSnapshotKeywords || len(res.Items) != 1 {
			t.Fatalf("unexpected match result: %+v", res)
		}
		item := res.Items[0]
		if item.Advisor.ID != "stanford-alice-chen" || item.Level != "related" {
			t.Errorf("got id=%q level=%q, want stanford-alice-chen / related", item.Advisor.ID, item.Level)
		}
		if len(item.Evidence) != 1 || item.Evidence[0].Title != "Mock Language Models" || item.Evidence[0].Year != 2025 {
			t.Errorf("unexpected paper evidence: %+v", item.Evidence)
		}
	})

	t.Run("F20 single Chinese field term returns limited", func(t *testing.T) {
		res, err := matchSvc.MatchProfile(ctx, MatchInput{
			Direction: "自然语言处理",
		})
		if err != nil {
			t.Fatalf("MatchProfile: %v", err)
		}
		if len(res.Items) != 1 || res.Items[0].Level != "limited" {
			t.Errorf("expected 1 limited match, got %+v", res.Items)
		}
	})

	t.Run("empty input returns ErrEmptyProfile", func(t *testing.T) {
		if _, err := matchSvc.MatchProfile(ctx, MatchInput{Direction: "  ", Summary: ""}); !errors.Is(err, ErrEmptyProfile) {
			t.Errorf("err = %v, want ErrEmptyProfile", err)
		}
	})
}

func TestDraftService(t *testing.T) {
	_, draftSvc := seedGenerationServices()
	ctx := context.Background()

	t.Run("F21/F22 variants produce distinct single-line subjects and include experience", func(t *testing.T) {
		first, err := draftSvc.CreateDraft(ctx, DraftInput{
			AdvisorID:  "stanford-alice-chen",
			Experience: "My research project on <eval> & compression.",
			Variant:    1,
		})
		if err != nil {
			t.Fatalf("variant 1: %v", err)
		}
		second, err := draftSvc.CreateDraft(ctx, DraftInput{
			AdvisorID:  "stanford-alice-chen",
			Experience: "My research project on <eval> & compression.",
			Variant:    2,
		})
		if err != nil {
			t.Fatalf("variant 2: %v", err)
		}
		if first.Subject == second.Subject {
			t.Errorf("expected distinct subjects for variant 1 vs 2, both got %q", first.Subject)
		}
		if strings.ContainsAny(first.Subject, "\r\n") || strings.ContainsAny(second.Subject, "\r\n") {
			t.Errorf("subjects must be strictly single-line")
		}
		if !strings.Contains(first.Body, "Dear Professor Chen,") {
			t.Errorf("expected verified professor greeting, got:\n%s", first.Body)
		}
		if !strings.Contains(first.Body, "[target program]") || strings.Contains(first.Body, "Stanford University PhD program") {
			t.Errorf("expected [target program] placeholder instead of fabricated school PhD program:\n%s", first.Body)
		}
		if containsString(first.MissingFields, "advisor_title") {
			t.Errorf("verified professor should not list advisor_title in missingFields: %v", first.MissingFields)
		}
		if !containsString(first.MissingFields, "program") {
			t.Errorf("expected program in missingFields: %v", first.MissingFields)
		}
		if !strings.Contains(second.Body, "My research project on <eval> & compression.") {
			t.Errorf("expected literal plain-text experience in body, got:\n%s", second.Body)
		}
		if first.TemplateID != TemplateFirstContact || second.TemplateID != TemplateExploratoryFit {
			t.Errorf("unexpected template IDs: %q, %q", first.TemplateID, second.TemplateID)
		}
	})

	t.Run("non-professor advisor uses title placeholder and never assumes Professor", func(t *testing.T) {
		res, err := draftSvc.CreateDraft(ctx, DraftInput{
			AdvisorID:  "mit-carol-wang",
			Experience: "Worked on robot manipulation.",
			Variant:    1,
		})
		if err != nil {
			t.Fatalf("CreateDraft(non-professor): %v", err)
		}
		if !strings.Contains(res.Body, "Dear [Confirm title] Wang,") {
			t.Errorf("expected [Confirm title] salutation for Research Scientist, got:\n%s", res.Body)
		}
		if strings.Contains(res.Body, "Professor") {
			t.Errorf("non-professor advisor must not be addressed as Professor:\n%s", res.Body)
		}
		if !strings.Contains(res.Body, "[target program]") {
			t.Errorf("expected [target program] placeholder:\n%s", res.Body)
		}
		if !containsString(res.MissingFields, "advisor_title") || !containsString(res.MissingFields, "program") {
			t.Errorf("expected advisor_title and program in missingFields, got %v", res.MissingFields)
		}
	})

	t.Run("empty experience adds placeholder and missingFields entry", func(t *testing.T) {
		res, err := draftSvc.CreateDraft(ctx, DraftInput{AdvisorID: "stanford-alice-chen"})
		if err != nil {
			t.Fatalf("CreateDraft: %v", err)
		}
		if !strings.Contains(res.Body, fallbackExperienceSentence) {
			t.Errorf("expected fallback experience placeholder in body")
		}
	})

	t.Run("unknown advisor and invalid variant return expected errors", func(t *testing.T) {
		if _, err := draftSvc.CreateDraft(ctx, DraftInput{AdvisorID: "unknown", Variant: 1}); !errors.Is(err, ErrAdvisorNotFound) {
			t.Errorf("err = %v, want ErrAdvisorNotFound", err)
		}
		if _, err := draftSvc.CreateDraft(ctx, DraftInput{AdvisorID: "stanford-alice-chen", Variant: 3}); !errors.Is(err, ErrInvalidParameter) {
			t.Errorf("err = %v, want ErrInvalidParameter", err)
		}
	})
}
