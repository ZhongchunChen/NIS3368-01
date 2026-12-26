package handler

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type stubSnapshotStore struct {
	snaps []model.FacultySnapshot
}

func (s *stubSnapshotStore) ListSnapshots(ctx context.Context) ([]model.FacultySnapshot, error) {
	return s.snaps, nil
}

func (s *stubSnapshotStore) GetLatestSnapshot(ctx context.Context) (*model.FacultySnapshot, error) {
	if len(s.snaps) == 0 {
		return nil, repository.ErrNotFound
	}
	cp := s.snaps[0]
	return &cp, nil
}

func (s *stubSnapshotStore) GetSnapshotByDate(ctx context.Context, date time.Time) (*model.FacultySnapshot, error) {
	want := date.Format("2006-01-02")
	for _, snap := range s.snaps {
		if model.FormatDate(snap.SnapshotDate) == want {
			cp := snap
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

type stubSchoolStore struct {
	schools []model.School
}

func (s *stubSchoolStore) ListSchools(ctx context.Context, filter repository.SchoolFilter) ([]model.School, int64, error) {
	return s.schools, int64(len(s.schools)), nil
}

func (s *stubSchoolStore) ListAllSchoolNames(ctx context.Context, snapshotDate time.Time) ([]string, error) {
	names := make([]string, 0, len(s.schools))
	for _, sc := range s.schools {
		names = append(names, sc.NameEN)
	}
	return names, nil
}

func (s *stubSchoolStore) GetSchoolByKey(ctx context.Context, snapshotDate time.Time, schoolKey string) (*model.School, error) {
	for _, sc := range s.schools {
		if sc.SchoolKey == schoolKey {
			cp := sc
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func setupCatalogTestRouter() *gin.Engine {
	gin.SetMode(gin.TestMode)
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)

	snapSvc := service.NewSnapshotService(&stubSnapshotStore{
		snaps: []model.FacultySnapshot{
			{SnapshotDate: snapDate, PublicationYearFrom: 2022, PublicationYearTo: 2026, Manifest: model.JSONRaw(`{}`)},
		},
	})
	schoolSvc := service.NewSchoolService(snapSvc, &stubSchoolStore{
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
				Sources:            model.JSONRaw(`{}`),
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
				RankSourceURL:      "https://example.test/rank",
				ArchiveName:        "mit.zip",
				Coverage:           model.JSONRaw(`{"personnel":1}`),
				Programs:           model.JSONRaw(`{}`),
				Sources:            model.JSONRaw(`{}`),
				CSRankingsCoverage: model.JSONRaw(`{}`),
			},
		},
	})

	filterH := NewFilterHandler(schoolSvc)
	schoolH := NewSchoolHandler(snapSvc, schoolSvc)

	r := gin.New()
	r.Use(middleware.RequestID())
	r.GET("/api/v1/filters", filterH.GetFilters)
	r.GET("/api/v1/snapshots", schoolH.ListSnapshots)
	r.GET("/api/v1/schools", schoolH.ListSchools)
	r.GET("/api/v1/schools/:school_key", schoolH.GetSchool)
	return r
}

func TestFilterHandler(t *testing.T) {
	r := setupCatalogTestRouter()

	t.Run("GET /api/v1/filters returns expected dictionary", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/filters", nil))

		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		var body struct {
			Data service.FiltersDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if body.Data.SnapshotDate != "2026-12-07" || body.Data.Dataset != "faculty-snapshot" {
			t.Errorf("unexpected filters metadata: %+v", body.Data)
		}
		if len(body.Data.Schools) != 2 || body.Data.Schools[0] != "Massachusetts Institute of Technology" {
			t.Errorf("unexpected schools: %v", body.Data.Schools)
		}
	})

	t.Run("unknown query param returns 400 unknown_parameter", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/filters?unexpected=1", nil))

		if rec.Code != http.StatusBadRequest {
			t.Fatalf("status = %d, want 400", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeUnknownParam {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeUnknownParam)
		}
	})

	t.Run("invalid snapshot_date returns 400 and missing snapshot returns 404", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/filters?snapshot_date=bad", nil))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("status = %d, want 400", rec.Code)
		}

		rec = httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/filters?snapshot_date=2025-01-01", nil))
		if rec.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404", rec.Code)
		}
	})
}

func TestSchoolHandler_ValidationAndResponses(t *testing.T) {
	r := setupCatalogTestRouter()

	t.Run("GET /api/v1/snapshots returns list and latest", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/snapshots", nil))
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		if !strings.Contains(rec.Body.String(), `"latest":"2026-12-07"`) {
			t.Errorf("unexpected snapshots response: %s", rec.Body.String())
		}
	})

	t.Run("GET /api/v1/schools validates bounds, allowlists, and lengths", func(t *testing.T) {
		badRequests := []struct {
			url      string
			wantCode string
		}{
			{"/api/v1/schools?foo=bar", response.CodeUnknownParam},
			{"/api/v1/schools?sort=invalid", response.CodeInvalidParam},
			{"/api/v1/schools?page=0", response.CodeInvalidParam},
			{"/api/v1/schools?page_size=51", response.CodeInvalidParam},
			{"/api/v1/schools?page_size=0", response.CodeInvalidParam},
			{"/api/v1/schools?school_key=BAD_UPPER", response.CodeInvalidParam},
			{"/api/v1/schools?q=" + strings.Repeat("a", 121), response.CodeInvalidField},
		}

		for _, tc := range badRequests {
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.url, nil))
			if rec.Code != http.StatusBadRequest {
				t.Errorf("GET %s status = %d, want 400", tc.url, rec.Code)
				continue
			}
			var env response.ErrorEnvelope
			if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
				t.Errorf("GET %s unmarshal error: %v", tc.url, err)
				continue
			}
			if env.Error.Code != tc.wantCode {
				t.Errorf("GET %s error.code = %q, want %q", tc.url, env.Error.Code, tc.wantCode)
			}
		}
	})

	t.Run("GET /api/v1/schools/:school_key returns detail or 404", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/schools/stanford", nil))
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		if !strings.Contains(rec.Body.String(), `"personnel":2`) {
			t.Errorf("expected coverage JSON in school detail: %s", rec.Body.String())
		}

		rec = httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/schools/unknown", nil))
		if rec.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404", rec.Code)
		}

		rec = httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/schools/INVALID!", nil))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("status = %d, want 400", rec.Code)
		}
	})
}
