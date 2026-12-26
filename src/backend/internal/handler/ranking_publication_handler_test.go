package handler

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type stubRankingStore struct{}

func (s *stubRankingStore) ListFacultyForRanking(ctx context.Context, snapshotDate time.Time, periodFrom, periodTo uint16) ([]repository.FacultyRankingRow, map[string][]model.FacultyResearchEvidence, error) {
	return nil, map[string][]model.FacultyResearchEvidence{}, nil
}

type stubPublicationStore struct{}

func (s *stubPublicationStore) ListPublications(ctx context.Context, filter repository.PublicationFilter) ([]model.Publication, int64, error) {
	return nil, 0, nil
}

func (s *stubPublicationStore) ListFacultyIDsByPublications(ctx context.Context, snapshotDate time.Time, dblpKeys []string) (map[string][]string, error) {
	return map[string][]string{}, nil
}

func (s *stubPublicationStore) ListSchoolVenueStats(ctx context.Context, filter repository.VenueStatsFilter) ([]repository.SchoolVenueStatRow, int64, int64, error) {
	return nil, 0, 0, nil
}

func TestRankingAndPublicationHandlers_Validation(t *testing.T) {
	gin.SetMode(gin.TestMode)
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	snapSvc := service.NewSnapshotService(&stubSnapshotStore{
		snaps: []model.FacultySnapshot{
			{SnapshotDate: snapDate, PublicationYearFrom: 2022, PublicationYearTo: 2026, Manifest: model.JSONRaw(`{}`)},
		},
	})
	fStore := &stubFacultyStore{
		hydration: repository.FacultyHydration{
			EvidenceByFaculty:     map[string][]model.FacultyResearchEvidence{},
			AdmissionsByFaculty:   map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{},
		},
	}

	rankH := NewRankingHandler(service.NewRankingService(snapSvc, &stubRankingStore{}, fStore))
	pubH := NewPublicationHandler(service.NewPublicationService(snapSvc, &stubPublicationStore{}))

	r := gin.New()
	r.Use(middleware.RequestID())
	r.GET("/api/v1/rankings", rankH.GetRankings)
	r.GET("/api/v1/publications", pubH.ListPublications)
	r.GET("/api/v1/stats/venues", pubH.GetVenueStats)

	badCases := []struct {
		url      string
		wantCode string
	}{
		{"/api/v1/rankings?bad=1", response.CodeUnknownParam},
		{"/api/v1/rankings?bad=%ZZ", response.CodeInvalidParam},
		{"/api/v1/rankings?period=decade", response.CodeInvalidParam},
		{"/api/v1/rankings?sort=other", response.CodeInvalidParam},
		{"/api/v1/rankings?order=random", response.CodeInvalidParam},
		{"/api/v1/rankings?page_size=51", response.CodeInvalidParam},
		{"/api/v1/publications?extra=1", response.CodeUnknownParam},
		{"/api/v1/publications?year_from=2026&year_to=2024", response.CodeInvalidParam},
		{"/api/v1/publications?school_key=BAD!", response.CodeInvalidParam},
		{"/api/v1/publications?faculty_id=BAD!", response.CodeInvalidParam},
		{"/api/v1/stats/venues?extra=1", response.CodeUnknownParam},
		{"/api/v1/stats/venues?year_from=1900", response.CodeInvalidParam},
	}

	for _, tc := range badCases {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.url, nil))
		if rec.Code != http.StatusBadRequest {
			t.Errorf("GET %s status = %d, want 400", tc.url, rec.Code)
			continue
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Errorf("GET %s unmarshal: %v", tc.url, err)
			continue
		}
		if env.Error.Code != tc.wantCode {
			t.Errorf("GET %s code = %q, want %q", tc.url, env.Error.Code, tc.wantCode)
		}
	}
}
