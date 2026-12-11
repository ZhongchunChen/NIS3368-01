package service

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

type fakeRankingStore struct {
	rows       []repository.FacultyRankingRow
	evidence   map[string][]model.FacultyResearchEvidence
	lastFrom   uint16
	lastTo     uint16
	periodFn   func(facultyID string, from, to uint16) int
}

func (f *fakeRankingStore) ListFacultyForRanking(ctx context.Context, snapshotDate time.Time, periodFrom, periodTo uint16) ([]repository.FacultyRankingRow, map[string][]model.FacultyResearchEvidence, error) {
	f.lastFrom = periodFrom
	f.lastTo = periodTo
	out := make([]repository.FacultyRankingRow, len(f.rows))
	copy(out, f.rows)
	if f.periodFn != nil {
		for i := range out {
			out[i].PeriodPubs = f.periodFn(out[i].FacultyID, periodFrom, periodTo)
		}
	}
	return out, f.evidence, nil
}

type fakePublicationStore struct {
	pubs          []model.Publication
	facultyByKey  map[string][]string
	venueRows     []repository.SchoolVenueStatRow
	distinctTotal int64
}

func (f *fakePublicationStore) ListPublications(ctx context.Context, filter repository.PublicationFilter) ([]model.Publication, int64, error) {
	return f.pubs, int64(len(f.pubs)), nil
}

func (f *fakePublicationStore) ListFacultyIDsByPublications(ctx context.Context, snapshotDate time.Time, dblpKeys []string) (map[string][]string, error) {
	return f.facultyByKey, nil
}

func (f *fakePublicationStore) ListSchoolVenueStats(ctx context.Context, filter repository.VenueStatsFilter) ([]repository.SchoolVenueStatRow, int64, int64, error) {
	return f.venueRows, int64(len(f.venueRows)), f.distinctTotal, nil
}

func TestRankingService_PeriodNullRankAndFieldFilter(t *testing.T) {
	snapSvc, _, _ := seedTestServices()
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	citesAlice := uint32(1200)
	citesCarol := uint32(4200)
	dblpAlice := uint32(18)
	dblpCarol := uint32(35)

	rStore := &fakeRankingStore{
		rows: []repository.FacultyRankingRow{
			{
				FacultyWithSchool: repository.FacultyWithSchool{
					Faculty: model.Faculty{
						SnapshotDate:          snapDate,
						FacultyID:             "stanford-alice-chen",
						SchoolKey:             "stanford",
						Name:                  "Alice Chen",
						DBLPIndexedTotal:      &dblpAlice,
						ScholarTotalCitations: &citesAlice,
					},
					SchoolNameEN: "Stanford University",
				},
				TotalSnapshotPubs: 2,
			},
			{
				FacultyWithSchool: repository.FacultyWithSchool{
					Faculty: model.Faculty{
						SnapshotDate:          snapDate,
						FacultyID:             "mit-carol-wang",
						SchoolKey:             "mit",
						Name:                  "Carol Wang",
						DBLPIndexedTotal:      &dblpCarol,
						ScholarTotalCitations: &citesCarol,
					},
					SchoolNameEN: "Massachusetts Institute of Technology",
				},
				TotalSnapshotPubs: 3,
			},
			{
				FacultyWithSchool: repository.FacultyWithSchool{
					Faculty: model.Faculty{
						SnapshotDate: snapDate,
						FacultyID:    "stanford-unknown-dblp",
						SchoolKey:    "stanford",
						Name:         "Unknown DBLP",
						// Both TotalSnapshotPubs=0 and DBLPIndexedTotal=nil -> publications=null, rank=null
					},
					SchoolNameEN: "Stanford University",
				},
				TotalSnapshotPubs: 0,
			},
		},
		evidence: map[string][]model.FacultyResearchEvidence{
			"stanford-alice-chen": {
				{EvidenceKind: model.EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Natural language processing"},
			},
			"mit-carol-wang": {
				{EvidenceKind: model.EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Robotics"},
			},
		},
		periodFn: func(facultyID string, from, to uint16) int {
			if from == 2025 {
				// Recent window: Alice has 2, Carol has 1
				if facultyID == "stanford-alice-chen" {
					return 2
				}
				if facultyID == "mit-carol-wang" {
					return 1
				}
				return 0
			}
			// All window: Carol has 3, Alice has 2
			if facultyID == "mit-carol-wang" {
				return 3
			}
			if facultyID == "stanford-alice-chen" {
				return 2
			}
			return 0
		},
	}

	fStore := &fakeFacultyStore{
		hydration: repository.FacultyHydration{
			EvidenceByFaculty:     map[string][]model.FacultyResearchEvidence{},
			AdmissionsByFaculty:   map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{},
		},
	}

	svc := NewRankingService(snapSvc, rStore, fStore)
	ctx := context.Background()

	t.Run("all period ranks Carol #1, Alice #2, unknown DBLP null rank & rankScore", func(t *testing.T) {
		res, err := svc.GetRankings(ctx, RankingInput{Period: "all"})
		if err != nil {
			t.Fatalf("GetRankings(all): %v", err)
		}
		if rStore.lastFrom != 2022 || rStore.lastTo != 2026 {
			t.Errorf("period window = %d..%d, want 2022..2026", rStore.lastFrom, rStore.lastTo)
		}
		if len(res.Items) != 3 {
			t.Fatalf("len(items) = %d, want 3", len(res.Items))
		}
		if res.Items[0].ID != "mit-carol-wang" || res.Items[0].Rank == nil || *res.Items[0].Rank != 1 {
			t.Errorf("item 0 = %+v, want carol rank 1", res.Items[0])
		}
		if res.Items[1].ID != "stanford-alice-chen" || res.Items[1].Rank == nil || *res.Items[1].Rank != 2 {
			t.Errorf("item 1 = %+v, want alice rank 2", res.Items[1])
		}
		if res.Items[2].ID != "stanford-unknown-dblp" || res.Items[2].Rank != nil || res.Items[2].Publications != nil {
			t.Errorf("item 2 = %+v, expected nil rank and nil publications", res.Items[2])
		}

		raw, _ := json.Marshal(res.Items[2])
		if !strings.Contains(string(raw), `"rank":null`) || !strings.Contains(string(raw), `"rankScore":null`) {
			t.Errorf("expected explicit null rank and rankScore in JSON: %s", string(raw))
		}
	})

	t.Run("recent period switches window to 2025..2026 and promotes Alice to #1", func(t *testing.T) {
		res, err := svc.GetRankings(ctx, RankingInput{Period: "recent"})
		if err != nil {
			t.Fatalf("GetRankings(recent): %v", err)
		}
		if rStore.lastFrom != 2025 || rStore.lastTo != 2026 {
			t.Errorf("period window = %d..%d, want 2025..2026", rStore.lastFrom, rStore.lastTo)
		}
		if res.Items[0].ID != "stanford-alice-chen" || *res.Items[0].Rank != 1 {
			t.Errorf("expected alice #1 in recent period, got %+v", res.Items[0])
		}
	})

	t.Run("field filter narrows to matching academic field", func(t *testing.T) {
		res, err := svc.GetRankings(ctx, RankingInput{Field: "自然语言处理"})
		if err != nil {
			t.Fatalf("GetRankings(NLP): %v", err)
		}
		if res.Total != 1 || res.Items[0].ID != "stanford-alice-chen" {
			t.Errorf("expected only alice for 自然语言处理, got %+v", res.Items)
		}
	})

	t.Run("NULLs stay last regardless of asc or desc order", func(t *testing.T) {
		for _, order := range []string{"asc", "desc"} {
			res, err := svc.GetRankings(ctx, RankingInput{Sort: "citations", Order: order})
			if err != nil {
				t.Fatalf("order=%s err=%v", order, err)
			}
			if res.Items[2].ID != "stanford-unknown-dblp" {
				t.Errorf("order=%s: expected nil citations last, got %s", order, res.Items[2].ID)
			}
		}
	})

	t.Run("sort=rankScore preserves Step 1 base rank order when all rankScores are null", func(t *testing.T) {
		for _, order := range []string{"asc", "desc"} {
			res, err := svc.GetRankings(ctx, RankingInput{Period: "all", Sort: "rankScore", Order: order})
			if err != nil {
				t.Fatalf("order=%s err=%v", order, err)
			}
			// Base rank order for all period is Carol (#1, 3 pubs), Alice (#2, 2 pubs), Unknown (#null).
			// If wrongly tie-broken by name, Alice would precede Carol.
			if res.Items[0].ID != "mit-carol-wang" || res.Items[1].ID != "stanford-alice-chen" || res.Items[2].ID != "stanford-unknown-dblp" {
				t.Errorf("order=%s: got [%s, %s, %s], want base rank order [mit-carol-wang, stanford-alice-chen, stanford-unknown-dblp]",
					order, res.Items[0].ID, res.Items[1].ID, res.Items[2].ID)
			}
		}
	})

	t.Run("invalid enum inputs rejected", func(t *testing.T) {
		for _, bad := range []RankingInput{
			{Field: "不存在的方向"},
			{Region: "英国"},
			{Period: "decade"},
			{Sort: "bad"},
			{Order: "sideways"},
		} {
			if _, err := svc.GetRankings(ctx, bad); !errors.Is(err, ErrInvalidParameter) {
				t.Errorf("input %+v: err = %v, want ErrInvalidParameter", bad, err)
			}
		}
	})
}

func TestPublicationService_ListAndVenueStats(t *testing.T) {
	snapSvc, _, _ := seedTestServices()
	httpsURL := "https://example.test/papers/icml-2026"
	httpURL := "http://insecure.example.test/paper"

	pStore := &fakePublicationStore{
		pubs: []model.Publication{
			{DBLPKey: "conf/icml/Shared2026", PublicationYear: 2026, Title: "Mock Shared Learning", Venue: "ICML", URL: &httpsURL},
			{DBLPKey: "conf/acl/Insecure2025", PublicationYear: 2025, Title: "Insecure URL Paper", Venue: "ACL", URL: &httpURL},
		},
		facultyByKey: map[string][]string{
			"conf/icml/Shared2026": {"mit-carol-wang", "stanford-alice-chen"},
		},
		venueRows: []repository.SchoolVenueStatRow{
			{SchoolKey: "mit", NameEN: "MIT", NameZH: "麻省理工学院", Venue: "ICML", PaperCount: 1},
			{SchoolKey: "stanford", NameEN: "Stanford University", NameZH: "斯坦福大学", Venue: "ICML", PaperCount: 1},
		},
		distinctTotal: 1,
	}

	svc := NewPublicationService(snapSvc, pStore)
	ctx := context.Background()

	list, err := svc.ListPublications(ctx, PublicationListInput{Page: 1, PageSize: 30})
	if err != nil {
		t.Fatalf("ListPublications: %v", err)
	}
	if list.Total != 2 || len(list.Items[0].FacultyIDs) != 2 {
		t.Fatalf("unexpected publication list: %+v", list)
	}
	if list.Items[1].URL != nil {
		t.Errorf("expected insecure http paper URL to sanitize to nil")
	}

	y2026, y2024 := uint16(2026), uint16(2024)
	if _, err := svc.ListPublications(ctx, PublicationListInput{YearFrom: &y2026, YearTo: &y2024}); !errors.Is(err, ErrInvalidParameter) {
		t.Errorf("expected ErrInvalidParameter when year_from > year_to, got %v", err)
	}

	stats, err := svc.GetVenueStats(ctx, VenueStatsInput{Venue: "ICML"})
	if err != nil {
		t.Fatalf("GetVenueStats: %v", err)
	}
	if stats.DistinctPaperTotal != 1 || stats.Total != 2 || stats.YearFrom != 2022 || stats.YearTo != 2026 {
		t.Errorf("unexpected venue stats: %+v", stats)
	}
}
