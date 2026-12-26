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

type stubFacultyStore struct {
	rows      []repository.FacultyWithSchool
	hydration repository.FacultyHydration
}

func (s *stubFacultyStore) ListFaculty(ctx context.Context, filter repository.FacultyFilter) ([]repository.FacultyWithSchool, int64, error) {
	return s.rows, int64(len(s.rows)), nil
}

func (s *stubFacultyStore) GetFacultyByID(ctx context.Context, snapshotDate time.Time, facultyID string) (*repository.FacultyWithSchool, error) {
	for _, row := range s.rows {
		if row.FacultyID == facultyID {
			cp := row
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func (s *stubFacultyStore) HydrateFaculty(ctx context.Context, snapshotDate time.Time, facultyIDs []string) (repository.FacultyHydration, error) {
	return s.hydration, nil
}

func setupAdvisorTestRouter() *gin.Engine {
	gin.SetMode(gin.TestMode)
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	aliceURL := "https://example.test/stanford/alice"
	aliceCites := uint32(1200)

	snapSvc := service.NewSnapshotService(&stubSnapshotStore{
		snaps: []model.FacultySnapshot{
			{SnapshotDate: snapDate, PublicationYearFrom: 2022, PublicationYearTo: 2026, Manifest: model.JSONRaw(`{}`)},
		},
	})
	schoolStore := &stubSchoolStore{
		schools: []model.School{
			{SnapshotDate: snapDate, SchoolKey: "stanford", NameEN: "Stanford University", NameZH: "斯坦福大学", ShortName: "Stanford", USNewsRank: 1, SourceRankRow: 1},
		},
	}
	fStore := &stubFacultyStore{
		rows: []repository.FacultyWithSchool{
			{
				Faculty: model.Faculty{
					SnapshotDate:          snapDate,
					FacultyID:             "stanford-alice-chen",
					SchoolKey:             "stanford",
					Name:                  "Alice Chen",
					OfficialProfileURL:    &aliceURL,
					ScholarTotalCitations: &aliceCites,
					ScholarObservedAt:     &snapDate,
					Profile:               model.JSONRaw(`{"tags":["secret"],"outreach":"hidden"}`),
				},
				SchoolNameEN: "Stanford University",
			},
		},
		hydration: repository.FacultyHydration{
			EvidenceByFaculty:     map[string][]model.FacultyResearchEvidence{},
			AdmissionsByFaculty:   map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{},
		},
	}

	facultySvc := service.NewFacultyService(snapSvc, schoolStore, fStore)
	advisorH := NewAdvisorHandler(facultySvc)

	r := gin.New()
	r.Use(middleware.RequestID())
	r.GET("/api/v1/advisors", advisorH.ListAdvisors)
	r.GET("/api/v1/advisors/:id", advisorH.GetAdvisor)
	return r
}

func TestAdvisorHandler_ValidationAndSecurity(t *testing.T) {
	r := setupAdvisorTestRouter()

	t.Run("S08 and parameter bounds return 400", func(t *testing.T) {
		badCases := []struct {
			url      string
			wantCode string
		}{
			{"/api/v1/advisors?sort=other", response.CodeInvalidParam},
			{"/api/v1/advisors?unknown_key=1", response.CodeUnknownParam},
			{"/api/v1/advisors?q=" + strings.Repeat("a", 121), response.CodeInvalidField},
			{"/api/v1/advisors?id=BAD_UPPER", response.CodeInvalidParam},
			{"/api/v1/advisors?page=0", response.CodeInvalidParam},
			{"/api/v1/advisors?page_size=51", response.CodeInvalidParam},
			{"/api/v1/advisors?admission_year=1999", response.CodeInvalidParam},
			{"/api/v1/advisors?evidence_kind=bogus", response.CodeInvalidParam},
			{"/api/v1/advisors?venue_code=BAD!", response.CodeInvalidParam},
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
				t.Errorf("GET %s error.code = %q, want %q", tc.url, env.Error.Code, tc.wantCode)
			}
		}
	})

	t.Run("S09 detail exposes only whitelisted Advisor fields", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/advisors/stanford-alice-chen", nil))
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		var payload struct {
			Data map[string]any `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &payload); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		for _, forbidden := range []string{"tags", "recent", "outreach", "profile", "searchEvidence"} {
			if _, exists := payload.Data[forbidden]; exists {
				t.Errorf("forbidden internal key %q leaked in advisor detail", forbidden)
			}
		}
	})

	t.Run("F15 unknown advisor returns 404 advisor_not_found", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/advisors/unknown", nil))
		if rec.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeAdvisorNotFound {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeAdvisorNotFound)
		}
	})
}
