package handler

import (
	"bytes"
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

func setupGenerationTestRouter() *gin.Engine {
	gin.SetMode(gin.TestMode)
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	aliceURL := "https://example.test/stanford/alice"

	snapSvc := service.NewSnapshotService(&stubSnapshotStore{
		snaps: []model.FacultySnapshot{
			{SnapshotDate: snapDate, PublicationYearFrom: 2022, PublicationYearTo: 2026, Manifest: model.JSONRaw(`{}`)},
		},
	})
	fStore := &stubFacultyStore{
		rows: []repository.FacultyWithSchool{
			{
				Faculty: model.Faculty{
					SnapshotDate:       snapDate,
					FacultyID:          "stanford-alice-chen",
					SchoolKey:          "stanford",
					Name:               "Alice Chen",
					OfficialProfileURL: &aliceURL,
				},
				SchoolNameEN: "Stanford University",
			},
		},
		hydration: repository.FacultyHydration{
			EvidenceByFaculty: map[string][]model.FacultyResearchEvidence{
				"stanford-alice-chen": {
					{EvidenceKind: model.EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Natural language processing"},
				},
			},
			AdmissionsByFaculty:   map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{},
		},
	}

	matchSvc := service.NewMatchService(snapSvc, &stubRankingStore{}, fStore)
	draftSvc := service.NewDraftService(snapSvc, fStore)
	genH := NewGenerationHandler(matchSvc, draftSvc, 16*1024)

	r := gin.New()
	r.HandleMethodNotAllowed = true
	r.Use(middleware.RequestID())
	r.Use(middleware.SecurityHeaders())
	sameOrigin := middleware.SameOrigin([]string{"http://127.0.0.1:8080"})
	r.POST("/api/v1/matches", sameOrigin, genH.Match)
	r.POST("/api/v1/drafts", sameOrigin, genH.CreateDraft)
	r.NoMethod(func(c *gin.Context) {
		response.MethodNotAllowed(c, "method not allowed")
	})
	return r
}

func TestGenerationHandler_SecurityContract(t *testing.T) {
	r := setupGenerationTestRouter()

	newPost := func(path, body string) *http.Request {
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		req.Header.Set("Content-Type", "application/json")
		return req
	}

	t.Run("S02 rejects cross-origin POST to /drafts", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := newPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen"}`)
		req.Header.Set("Origin", "https://other.example")
		r.ServeHTTP(rec, req)
		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
	})

	t.Run("S03 rejects missing origin POST to /matches", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := newPost("/api/v1/matches", `{"direction":"nlp"}`)
		req.Header.Del("Origin")
		r.ServeHTTP(rec, req)
		if rec.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403", rec.Code)
		}
	})

	t.Run("S04 rejects non-JSON Content-Type with 415", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := newPost("/api/v1/matches", `{"direction":"nlp"}`)
		req.Header.Set("Content-Type", "text/plain")
		r.ServeHTTP(rec, req)
		if rec.Code != http.StatusUnsupportedMediaType {
			t.Fatalf("status = %d, want 415", rec.Code)
		}
	})

	t.Run("S05 rejects extra contact field without echoing it back", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := newPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","contact":"synthetic-contact"}`)
		r.ServeHTTP(rec, req)
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("status = %d, want 400", rec.Code)
		}
		if strings.Contains(rec.Body.String(), "synthetic-contact") || strings.Contains(rec.Body.String(), "contact") {
			t.Fatalf("extra field leaked in error response: %s", rec.Body.String())
		}
	})

	t.Run("S06 rejects oversized direction (>200 chars) and control chars", func(t *testing.T) {
		rec := httptest.NewRecorder()
		body := `{"direction":"` + strings.Repeat("a", 201) + `"}`
		r.ServeHTTP(rec, newPost("/api/v1/matches", body))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("oversized direction status = %d, want 400", rec.Code)
		}

		rec = httptest.NewRecorder()
		r.ServeHTTP(rec, newPost("/api/v1/matches", `{"direction":"line1\nline2"}`))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("newline in direction status = %d, want 400", rec.Code)
		}
	})

	t.Run("S07 rejects streaming body over 16 KiB with 413", func(t *testing.T) {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/api/v1/matches", bytes.NewReader(bytes.Repeat([]byte("a"), 16*1024+1)))
		req.ContentLength = -1
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		req.Header.Set("Content-Type", "application/json")
		r.ServeHTTP(rec, req)
		if rec.Code != http.StatusRequestEntityTooLarge {
			t.Fatalf("status = %d, want 413", rec.Code)
		}
	})

	t.Run("empty profile returns 400 empty_profile and wrong method returns 405", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, newPost("/api/v1/matches", `{}`))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("empty profile status = %d, want 400", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeEmptyProfile {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeEmptyProfile)
		}

		rec = httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/api/v1/matches", nil)
		req.Host = "127.0.0.1:8080"
		r.ServeHTTP(rec, req)
		if rec.Code != http.StatusMethodNotAllowed {
			t.Fatalf("GET /matches status = %d, want 405", rec.Code)
		}
	})

	t.Run("POST /api/v1/drafts returns plain text and 404 on unknown advisor", func(t *testing.T) {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, newPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","experience":"Work on <A & B>","variant":2}`))
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		var payload struct {
			Data service.DraftResultDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &payload); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if !strings.Contains(payload.Data.Body, "Work on <A & B>") {
			t.Errorf("expected plain text preserved in draft body, got %q", payload.Data.Body)
		}

		rec = httptest.NewRecorder()
		r.ServeHTTP(rec, newPost("/api/v1/drafts", `{"advisorId":"unknown"}`))
		if rec.Code != http.StatusNotFound {
			t.Fatalf("unknown advisor status = %d, want 404", rec.Code)
		}
	})
}
