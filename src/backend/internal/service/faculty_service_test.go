package service

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

type fakeFacultyStore struct {
	rows       []repository.FacultyWithSchool
	hydration  repository.FacultyHydration
	lastFilter repository.FacultyFilter
}

func (f *fakeFacultyStore) ListFaculty(ctx context.Context, filter repository.FacultyFilter) ([]repository.FacultyWithSchool, int64, error) {
	f.lastFilter = filter
	return f.rows, int64(len(f.rows)), nil
}

func (f *fakeFacultyStore) GetFacultyByID(ctx context.Context, snapshotDate time.Time, facultyID string) (*repository.FacultyWithSchool, error) {
	for _, row := range f.rows {
		if row.FacultyID == facultyID {
			cp := row
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func (f *fakeFacultyStore) HydrateFaculty(ctx context.Context, snapshotDate time.Time, facultyIDs []string) (repository.FacultyHydration, error) {
	return f.hydration, nil
}

func seedTestFacultyService() (*FacultyService, *fakeFacultyStore) {
	snapSvc, _, schoolStore := seedTestServices()
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	aliceURL := "https://example.test/stanford/alice"
	aliceCites := uint32(1200)
	alicePubs := uint32(18)

	fStore := &fakeFacultyStore{
		rows: []repository.FacultyWithSchool{
			{
				Faculty: model.Faculty{
					SnapshotDate:          snapDate,
					FacultyID:             "stanford-alice-chen",
					SchoolKey:             "stanford",
					Name:                  "Alice Chen",
					OfficialProfileURL:    &aliceURL,
					DBLPIndexedTotal:      &alicePubs,
					ScholarTotalCitations: &aliceCites,
					ScholarObservedAt:     &snapDate,
					Profile:               model.JSONRaw(`{"internal":"hidden"}`),
				},
				SchoolNameEN: "Stanford University",
			},
		},
		hydration: repository.FacultyHydration{
			EvidenceByFaculty: map[string][]model.FacultyResearchEvidence{
				"stanford-alice-chen": {
					{
						SnapshotDate:   snapDate,
						FacultyID:      "stanford-alice-chen",
						EvidenceKind:   model.EvidenceKindOfficialTopic,
						SourcePosition: 1,
						EvidenceText:   "Natural language processing",
					},
				},
			},
			AdmissionsByFaculty:   map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{},
		},
	}

	return NewFacultyService(snapSvc, schoolStore, fStore), fStore
}

func TestFacultyService_ListAndValidation(t *testing.T) {
	svc, store := seedTestFacultyService()
	ctx := context.Background()

	t.Run("valid list returns hydrated AdvisorDTO", func(t *testing.T) {
		res, err := svc.ListAdvisors(ctx, AdvisorListInput{
			School:   "Stanford University",
			Majors:   []string{"计算机科学"},
			IDs:      []string{"stanford-alice-chen", "stanford-alice-chen"},
			Query:    "  Alice   NLP ",
			Sort:     "citations",
			Page:     1,
			PageSize: 30,
		})
		if err != nil {
			t.Fatalf("ListAdvisors: %v", err)
		}
		if res.SnapshotDate != "2026-12-07" || res.Total != 1 || len(res.Items) != 1 {
			t.Fatalf("unexpected result: %+v", res)
		}
		if len(store.lastFilter.IDs) != 1 {
			t.Errorf("expected deduped IDs, got %v", store.lastFilter.IDs)
		}
		if len(store.lastFilter.QueryTerms) != 2 {
			t.Errorf("expected 2 query terms, got %v", store.lastFilter.QueryTerms)
		}
	})

	t.Run("invalid dictionary or enum values rejected", func(t *testing.T) {
		badInputs := []AdvisorListInput{
			{School: "Unknown University"},
			{College: "计算机学院"},
			{Majors: []string{"软件工程"}},
			{Majors: []string{"计算机科学", "计算机科学"}},
			{Sort: "other"},
			{EvidenceKind: "unknown_kind"},
		}
		for _, in := range badInputs {
			if _, err := svc.ListAdvisors(ctx, in); !errors.Is(err, ErrInvalidParameter) {
				t.Errorf("input %+v: err = %v, want ErrInvalidParameter", in, err)
			}
		}
	})

	t.Run("GetAdvisorByID returns DTO or ErrAdvisorNotFound", func(t *testing.T) {
		dto, err := svc.GetAdvisorByID(ctx, "", "stanford-alice-chen")
		if err != nil {
			t.Fatalf("GetAdvisorByID: %v", err)
		}
		if dto.ID != "stanford-alice-chen" || dto.Directions != "Natural language processing" {
			t.Errorf("unexpected dto: %+v", dto)
		}

		if _, err := svc.GetAdvisorByID(ctx, "", "unknown"); !errors.Is(err, ErrAdvisorNotFound) {
			t.Errorf("err = %v, want ErrAdvisorNotFound", err)
		}
	})
}
