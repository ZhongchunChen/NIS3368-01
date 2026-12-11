//go:build integration

package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"reflect"
	"testing"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

func TestHTTPIntegration_SnapshotsFiltersAndSchools(t *testing.T) {
	dsn := os.Getenv("TEST_MYSQL_DSN")
	if dsn == "" {
		dsn = "jiaoliu:mock-password@tcp(127.0.0.1:3307)/jiaoliu?charset=utf8mb4&parseTime=true&loc=Asia%2FShanghai&time_zone=%27%2B08%3A00%27"
	}

	cfg, err := config.LoadFromEnv(func(key string) (string, bool) {
		switch key {
		case "APP_ENV":
			return "test", true
		case "MYSQL_DSN":
			return dsn, true
		default:
			return "", false
		}
	})
	if err != nil {
		t.Fatalf("LoadFromEnv: %v", err)
	}

	db, err := repository.OpenMySQL(context.Background(), cfg, zap.NewNop())
	if err != nil {
		t.Fatalf("OpenMySQL: %v", err)
	}
	defer func() {
		if err := repository.CloseMySQL(db); err != nil {
			t.Errorf("CloseMySQL: %v", err)
		}
	}()

	snapshotRepo := repository.NewSnapshotRepository(db)
	schoolRepo := repository.NewSchoolRepository(db)
	facultyRepo := repository.NewFacultyRepository(db)
	snapshotSvc := service.NewSnapshotService(snapshotRepo)
	schoolSvc := service.NewSchoolService(snapshotSvc, schoolRepo)
	facultySvc := service.NewFacultyService(snapshotSvc, schoolRepo, facultyRepo)

	r := newRouter(cfg, zap.NewNop(), RouterDeps{
		ReadyChecks: map[string]handler.CheckFunc{
			"mysql": repository.PingMySQL(db),
		},
		SnapshotDateFn: snapshotSvc.LatestSnapshotDate,
		FilterHandler:  handler.NewFilterHandler(schoolSvc),
		SchoolHandler:  handler.NewSchoolHandler(snapshotSvc, schoolSvc),
		AdvisorHandler: handler.NewAdvisorHandler(facultySvc),
	})

	doGet := func(target string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet, target, nil)
		req.Host = "127.0.0.1:8080"
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, req)
		return rec
	}

	t.Run("GET /api/v1/health resolves latest snapshotDate from MySQL", func(t *testing.T) {
		rec := doGet("/api/v1/health")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		var body struct {
			Data struct {
				Status       string  `json:"status"`
				Mode         string  `json:"mode"`
				SnapshotDate *string `json:"snapshotDate"`
			} `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if body.Data.SnapshotDate == nil || *body.Data.SnapshotDate != "2026-12-07" {
			t.Errorf("snapshotDate = %v, want 2026-12-07", body.Data.SnapshotDate)
		}
	})

	t.Run("GET /api/v1/filters matches mock seed contract", func(t *testing.T) {
		rec := doGet("/api/v1/filters")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		var body struct {
			Data service.FiltersDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		got := body.Data
		wantSchools := []string{"Massachusetts Institute of Technology", "Stanford University"}
		if !reflect.DeepEqual(got.Schools, wantSchools) {
			t.Errorf("schools = %v, want %v", got.Schools, wantSchools)
		}
		if !reflect.DeepEqual(got.Majors, []string{"计算机科学"}) {
			t.Errorf("majors = %v, want [计算机科学]", got.Majors)
		}
		if !reflect.DeepEqual(got.Regions, []string{"美国"}) {
			t.Errorf("regions = %v, want [美国]", got.Regions)
		}
		if len(got.Fields) == 0 || got.Fields[0] != "全部方向" {
			t.Errorf("fields = %v, expected leading 全部方向", got.Fields)
		}
		wantPeriods := []service.PeriodDTO{
			{ID: "all", Label: "2022–2026"},
			{ID: "recent", Label: "2025–2026"},
		}
		if !reflect.DeepEqual(got.Periods, wantPeriods) {
			t.Errorf("periods = %+v, want %+v", got.Periods, wantPeriods)
		}
		if got.Dataset != "faculty-snapshot" || got.SnapshotDate != "2026-12-07" {
			t.Errorf("dataset=%q snapshotDate=%q", got.Dataset, got.SnapshotDate)
		}
	})

	t.Run("GET /api/v1/filters rejects unknown query parameter", func(t *testing.T) {
		rec := doGet("/api/v1/filters?bad=1")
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

	t.Run("GET /api/v1/schools supports rank/name sort, Chinese query, and LIKE escaping", func(t *testing.T) {
		rec := doGet("/api/v1/schools")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", rec.Code)
		}
		var list struct {
			Data service.SchoolListDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if list.Data.Total != 2 || list.Data.Items[0].SchoolKey != "stanford" || list.Data.Items[1].SchoolKey != "mit" {
			t.Errorf("expected stanford then mit by rank, got %+v", list.Data.Items)
		}

		rec = doGet("/api/v1/schools?sort=name")
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal sort=name: %v", err)
		}
		if list.Data.Items[0].SchoolKey != "mit" {
			t.Errorf("expected mit first when sort=name, got %s", list.Data.Items[0].SchoolKey)
		}

		rec = doGet("/api/v1/schools?q=" + url.QueryEscape("斯坦福"))
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal zh query: %v", err)
		}
		if list.Data.Total != 1 || list.Data.Items[0].SchoolKey != "stanford" {
			t.Errorf("expected only stanford for 斯坦福, got %+v", list.Data.Items)
		}

		// LIKE wildcard '%' must be escaped and match 0 rows, not all rows.
		rec = doGet("/api/v1/schools?q=" + url.QueryEscape("%"))
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal wildcard query: %v", err)
		}
		if list.Data.Total != 0 {
			t.Errorf("expected 0 results for literal '%%' query, got %d", list.Data.Total)
		}
	})

	t.Run("GET /api/v1/schools/:school_key returns detail and 404", func(t *testing.T) {
		rec := doGet("/api/v1/schools/stanford")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		var detail struct {
			Data service.SchoolDetailDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &detail); err != nil {
			t.Fatalf("unmarshal detail: %v", err)
		}
		if detail.Data.SchoolKey != "stanford" || detail.Data.USNewsRank != 1 {
			t.Errorf("unexpected detail: %+v", detail.Data)
		}

		rec = doGet("/api/v1/schools/nonexistent")
		if rec.Code != http.StatusNotFound {
			t.Fatalf("status = %d, want 404", rec.Code)
		}
	})

	t.Run("GET /api/v1/advisors supports sorting with NULLs last, NLP search, repeatable id, and backend filters", func(t *testing.T) {
		var list struct {
			Data service.AdvisorListDTO `json:"data"`
		}

		// Default list returns all 3 seeded advisors
		rec := doGet("/api/v1/advisors")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if list.Data.Total != 3 || list.Data.SnapshotDate != "2026-12-07" {
			t.Fatalf("expected 3 seeded advisors on 2026-12-07, got total=%d date=%q", list.Data.Total, list.Data.SnapshotDate)
		}

		// sort=citations puts Carol (4200), Alice (1200), Bob (null LAST!)
		rec = doGet("/api/v1/advisors?sort=citations")
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal sort=citations: %v", err)
		}
		gotOrder := []string{list.Data.Items[0].ID, list.Data.Items[1].ID, list.Data.Items[2].ID}
		wantOrder := []string{"mit-carol-wang", "stanford-alice-chen", "stanford-bob-lee"}
		if !reflect.DeepEqual(gotOrder, wantOrder) {
			t.Errorf("sort=citations order = %v, want %v", gotOrder, wantOrder)
		}
		if list.Data.Items[2].Citations != nil {
			t.Errorf("expected nil citations for stanford-bob-lee, got %v", *list.Data.Items[2].Citations)
		}

		// sort=publications puts Alice (2), Carol (1), Bob (0)
		rec = doGet("/api/v1/advisors?sort=publications")
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal sort=publications: %v", err)
		}
		gotOrder = []string{list.Data.Items[0].ID, list.Data.Items[1].ID, list.Data.Items[2].ID}
		wantOrder = []string{"stanford-alice-chen", "mit-carol-wang", "stanford-bob-lee"}
		if !reflect.DeepEqual(gotOrder, wantOrder) {
			t.Errorf("sort=publications order = %v, want %v", gotOrder, wantOrder)
		}

		// English and Chinese NLP queries both match Alice Chen
		for _, q := range []string{"Natural language", "自然语言处理"} {
			rec = doGet("/api/v1/advisors?q=" + url.QueryEscape(q))
			if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
				t.Fatalf("unmarshal q=%s: %v", q, err)
			}
			if list.Data.Total != 1 || list.Data.Items[0].ID != "stanford-alice-chen" {
				t.Errorf("q=%q expected only stanford-alice-chen, got %+v", q, list.Data.Items)
			}
		}

		// Repeatable id filtering
		rec = doGet("/api/v1/advisors?id=stanford-alice-chen&id=mit-carol-wang&sort=name")
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal repeatable id: %v", err)
		}
		if list.Data.Total != 2 || list.Data.Items[0].ID != "stanford-alice-chen" || list.Data.Items[1].ID != "mit-carol-wang" {
			t.Errorf("unexpected repeatable id result: %+v", list.Data.Items)
		}

		// Admission notice and venue filters
		rec = doGet("/api/v1/advisors?admission_degree=PhD&admission_year=2027&admission_status=looking")
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal admission filter: %v", err)
		}
		if list.Data.Total != 1 || list.Data.Items[0].ID != "stanford-alice-chen" {
			t.Errorf("expected only stanford-alice-chen for PhD 2027 looking, got %+v", list.Data.Items)
		}

		rec = doGet("/api/v1/advisors?venue_code=icml")
		if err := json.Unmarshal(rec.Body.Bytes(), &list); err != nil {
			t.Fatalf("unmarshal venue filter: %v", err)
		}
		if list.Data.Total != 1 || list.Data.Items[0].ID != "mit-carol-wang" {
			t.Errorf("expected only mit-carol-wang for venue_code=icml, got %+v", list.Data.Items)
		}

		// S08 invalid sort returns 400
		rec = doGet("/api/v1/advisors?sort=other")
		if rec.Code != http.StatusBadRequest {
			t.Errorf("sort=other status = %d, want 400", rec.Code)
		}
	})

	t.Run("GET /api/v1/advisors/:id returns whitelisted DTO with papers and admissions, or 404", func(t *testing.T) {
		rec := doGet("/api/v1/advisors/stanford-alice-chen")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		var body struct {
			Data model.AdvisorDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatalf("unmarshal advisor detail: %v", err)
		}
		if body.Data.ID != "stanford-alice-chen" || len(body.Data.Papers) != 2 || len(body.Data.Admissions) != 1 {
			t.Errorf("unexpected advisor detail: %+v", body.Data)
		}
		if body.Data.Admissions[0].PlannedMin != nil || body.Data.Admissions[0].PlannedMax == nil || *body.Data.Admissions[0].PlannedMax != 2 {
			t.Errorf("unexpected admission plannedMin/Max: %+v", body.Data.Admissions[0])
		}

		rec = doGet("/api/v1/advisors/unknown")
		if rec.Code != http.StatusNotFound {
			t.Fatalf("unknown advisor status = %d, want 404", rec.Code)
		}
	})
}
