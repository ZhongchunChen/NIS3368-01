package service

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

type fakeSnapshotStore struct {
	snapshots []model.FacultySnapshot
}

func (f *fakeSnapshotStore) ListSnapshots(ctx context.Context) ([]model.FacultySnapshot, error) {
	return f.snapshots, nil
}

func (f *fakeSnapshotStore) GetLatestSnapshot(ctx context.Context) (*model.FacultySnapshot, error) {
	if len(f.snapshots) == 0 {
		return nil, repository.ErrNotFound
	}
	s := f.snapshots[0]
	return &s, nil
}

func (f *fakeSnapshotStore) GetSnapshotByDate(ctx context.Context, date time.Time) (*model.FacultySnapshot, error) {
	want := date.Format("2006-01-02")
	for _, s := range f.snapshots {
		if model.FormatDate(s.SnapshotDate) == want {
			cp := s
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

type fakeSchoolStore struct {
	schools    []model.School
	lastFilter repository.SchoolFilter
}

func (f *fakeSchoolStore) ListSchools(ctx context.Context, filter repository.SchoolFilter) ([]model.School, int64, error) {
	f.lastFilter = filter
	return f.schools, int64(len(f.schools)), nil
}

func (f *fakeSchoolStore) ListAllSchoolNames(ctx context.Context, snapshotDate time.Time) ([]string, error) {
	names := make([]string, 0, len(f.schools))
	for _, s := range f.schools {
		names = append(names, s.NameEN)
	}
	return names, nil
}

func (f *fakeSchoolStore) GetSchoolByKey(ctx context.Context, snapshotDate time.Time, schoolKey string) (*model.School, error) {
	for _, s := range f.schools {
		if s.SchoolKey == schoolKey {
			cp := s
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func seedTestServices() (*SnapshotService, *SchoolService, *fakeSchoolStore) {
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	snaps := &fakeSnapshotStore{
		snapshots: []model.FacultySnapshot{
			{
				SnapshotDate:        snapDate,
				PublicationYearFrom: 2022,
				PublicationYearTo:   2026,
				Manifest:            model.JSONRaw(`{"mock":true}`),
			},
		},
	}
	schools := &fakeSchoolStore{
		schools: []model.School{
			{
				SnapshotDate:       snapDate,
				SchoolKey:          "stanford",
				NameEN:             "Stanford University",
				NameZH:             "斯坦福大学",
				ShortName:          "Stanford",
				USNewsRank:         1,
				SourceRankRow:      1,
				RankSourceURL:      "https://example.test/rank",
				ArchiveName:        "stanford.zip",
				Coverage:           model.JSONRaw(`{"personnel":2}`),
				Programs:           model.JSONRaw(`{}`),
				Sources:            model.JSONRaw(`{"mock":true}`),
				CSRankingsCoverage: model.JSONRaw(`{}`),
			},
			{
				SnapshotDate:       snapDate,
				SchoolKey:          "mit",
				NameEN:             "Massachusetts Institute of Technology",
				NameZH:             "麻省理工学院",
				ShortName:          "MIT",
				USNewsRank:         2,
				SourceRankRow:      2,
				RankSourceURL:      "http://insecure.example.test/rank",
				ArchiveName:        "mit.zip",
				Coverage:           model.JSONRaw(`{"personnel":1}`),
				Programs:           model.JSONRaw(`{}`),
				Sources:            model.JSONRaw(`{"mock":true}`),
				CSRankingsCoverage: model.JSONRaw(`{}`),
			},
		},
	}
	snapSvc := NewSnapshotService(snaps)
	schoolSvc := NewSchoolService(snapSvc, schools)
	return snapSvc, schoolSvc, schools
}

func TestSnapshotService_ResolveSnapshot(t *testing.T) {
	snapSvc, _, _ := seedTestServices()
	ctx := context.Background()

	t.Run("empty date resolves latest", func(t *testing.T) {
		snap, err := snapSvc.ResolveSnapshot(ctx, "")
		if err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
		if got := model.FormatDate(snap.SnapshotDate); got != "2026-12-07" {
			t.Errorf("snapshotDate = %q, want 2026-12-07", got)
		}
	})

	t.Run("explicit valid date resolves", func(t *testing.T) {
		snap, err := snapSvc.ResolveSnapshot(ctx, "2026-12-07")
		if err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
		if snap.PublicationYearFrom != 2022 || snap.PublicationYearTo != 2026 {
			t.Errorf("unexpected year window: %d..%d", snap.PublicationYearFrom, snap.PublicationYearTo)
		}
	})

	t.Run("malformed date returns ErrInvalidSnapshotDate", func(t *testing.T) {
		for _, bad := range []string{"2026/12/07", "2026-13-01", "not-a-date"} {
			if _, err := snapSvc.ResolveSnapshot(ctx, bad); !errors.Is(err, ErrInvalidSnapshotDate) {
				t.Errorf("ResolveSnapshot(%q) err = %v, want ErrInvalidSnapshotDate", bad, err)
			}
		}
	})

	t.Run("unknown date returns ErrSnapshotNotFound", func(t *testing.T) {
		if _, err := snapSvc.ResolveSnapshot(ctx, "2025-01-01"); !errors.Is(err, ErrSnapshotNotFound) {
			t.Errorf("err = %v, want ErrSnapshotNotFound", err)
		}
	})
}

func TestSchoolService_GetFilters(t *testing.T) {
	_, schoolSvc, _ := seedTestServices()

	got, err := schoolSvc.GetFilters(context.Background(), "")
	if err != nil {
		t.Fatalf("GetFilters failed: %v", err)
	}

	wantSchools := []string{"Massachusetts Institute of Technology", "Stanford University"}
	if !reflect.DeepEqual(got.Schools, wantSchools) {
		t.Errorf("Schools = %v, want %v", got.Schools, wantSchools)
	}
	if got.Colleges == nil || len(got.Colleges) != 0 {
		t.Errorf("Colleges = %v, want empty non-nil slice", got.Colleges)
	}
	if !reflect.DeepEqual(got.Majors, []string{"计算机科学"}) {
		t.Errorf("Majors = %v, want [计算机科学]", got.Majors)
	}
	if !reflect.DeepEqual(got.Regions, []string{"美国"}) {
		t.Errorf("Regions = %v, want [美国]", got.Regions)
	}
	wantFields := []string{"全部方向", "大语言模型", "自然语言处理", "多模态", "人工智能"}
	if !reflect.DeepEqual(got.Fields, wantFields) {
		t.Errorf("Fields = %v, want %v", got.Fields, wantFields)
	}
	wantPeriods := []PeriodDTO{
		{ID: "all", Label: "2022–2026"},
		{ID: "recent", Label: "2025–2026"},
	}
	if !reflect.DeepEqual(got.Periods, wantPeriods) {
		t.Errorf("Periods = %+v, want %+v", got.Periods, wantPeriods)
	}
	if got.Dataset != "faculty-snapshot" || got.SnapshotDate != "2026-12-07" {
		t.Errorf("Dataset=%q SnapshotDate=%q, want faculty-snapshot / 2026-12-07", got.Dataset, got.SnapshotDate)
	}
}

func TestSchoolService_ListAndDetail(t *testing.T) {
	_, schoolSvc, _ := seedTestServices()
	ctx := context.Background()

	list, err := schoolSvc.ListSchools(ctx, SchoolListInput{Page: 1, PageSize: 30})
	if err != nil {
		t.Fatalf("ListSchools: %v", err)
	}
	if list.SnapshotDate != "2026-12-07" || list.Total != 2 || len(list.Items) != 2 {
		t.Fatalf("unexpected list result: %+v", list)
	}
	if list.Items[0].RankSourceURL == nil || *list.Items[0].RankSourceURL != "https://example.test/rank" {
		t.Errorf("expected https rankSourceUrl for stanford, got %v", list.Items[0].RankSourceURL)
	}
	if list.Items[1].RankSourceURL != nil {
		t.Errorf("expected insecure http rankSourceUrl to sanitize to nil, got %q", *list.Items[1].RankSourceURL)
	}

	if _, err := schoolSvc.ListSchools(ctx, SchoolListInput{Sort: "invalid"}); !errors.Is(err, ErrInvalidParameter) {
		t.Errorf("expected ErrInvalidParameter for invalid sort, got %v", err)
	}

	detail, err := schoolSvc.GetSchoolByKey(ctx, "", "stanford")
	if err != nil {
		t.Fatalf("GetSchoolByKey: %v", err)
	}
	if detail.SchoolKey != "stanford" || string(detail.Coverage) != `{"personnel":2}` {
		t.Errorf("unexpected detail: %+v", detail)
	}

	if _, err := schoolSvc.GetSchoolByKey(ctx, "", "missing"); !errors.Is(err, ErrSchoolNotFound) {
		t.Errorf("expected ErrSchoolNotFound, got %v", err)
	}
}
