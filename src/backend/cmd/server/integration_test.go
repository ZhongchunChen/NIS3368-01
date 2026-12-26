//go:build integration

package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"reflect"
	"strings"
	"testing"
	"time"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type fixtureCaptcha struct{}

func (fixtureCaptcha) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.Method != http.MethodPost || req.URL.String() != "https://www.recaptcha.net/recaptcha/api/siteverify" || req.ParseForm() != nil || req.PostForm.Get("secret") != "fixture-only" {
		return nil, fmt.Errorf("unexpected request in offline captcha fixture")
	}
	body := fmt.Sprintf(`{"success":%t,"hostname":"127.0.0.1"}`, req.PostForm.Get("response") == "test-response")
	return &http.Response{StatusCode: http.StatusOK, Body: io.NopCloser(strings.NewReader(body))}, nil
}

func offlineAccountFixtures(t *testing.T) *mailer.Queue {
	t.Helper()
	// No request in this test process should be forwarded to an external host.
	transport := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = transport })
	http.DefaultTransport = fixtureCaptcha{}
	t.Setenv("RECAPTCHA_SITE_KEY", "fixture")
	t.Setenv("RECAPTCHA_SECRET_KEY", "fixture-only")
	t.Setenv("MAIL_KEYS", "fixture:"+base64.StdEncoding.EncodeToString(make([]byte, 32)))
	q, err := mailer.Load()
	if err != nil {
		t.Fatal(err)
	}
	return q
}

func TestHTTPIntegration_SnapshotsFiltersAndSchools(t *testing.T) {
	dsn := os.Getenv("TEST_MYSQL_DSN")
	if dsn == "" {
		t.Skip("set TEST_MYSQL_DSN for an isolated fixture database (database/mock/README.md)")
	}
	redisAddr := os.Getenv("TEST_REDIS_ADDR")
	if redisAddr == "" {
		t.Skip("set TEST_REDIS_ADDR for a disposable Redis")
	}
	redisPassword := os.Getenv("TEST_REDIS_PASSWORD")
	if redisPassword == "" {
		redisPassword = "dev-redis-password"
	}

	cfg, err := config.LoadFromEnv(func(key string) (string, bool) {
		switch key {
		case "APP_ENV":
			return "test", true
		case "MYSQL_DSN":
			return dsn, true
		case "REDIS_ADDR":
			return redisAddr, true
		case "REDIS_PASSWORD":
			return redisPassword, true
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

	redisClient, err := repository.OpenRedis(context.Background(), cfg.Redis, zap.NewNop())
	if err != nil {
		t.Fatalf("OpenRedis: %v", err)
	}
	defer func() {
		if err := repository.CloseRedis(redisClient); err != nil {
			t.Errorf("CloseRedis: %v", err)
		}
	}()

	snapshotRepo := repository.NewSnapshotRepository(db)
	schoolRepo := repository.NewSchoolRepository(db)
	facultyRepo := repository.NewFacultyRepository(db)
	publicationRepo := repository.NewPublicationRepository(db)
	userRepo := repository.NewUserRepository(db)
	userRepo.Queue = offlineAccountFixtures(t)
	authStateStore := repository.NewRedisAuthStateStore(redisClient)
	rateLimiter := repository.NewRedisRateLimiter(redisClient)
	quotaStore := repository.NewRedisQuotaStore(redisClient)
	queryCache := repository.NewRedisQueryCache(redisClient)
	jwtMgr, err := service.NewJWTManager(cfg.JWT.Secret, cfg.JWT.Issuer, cfg.JWT.AccessTTL)
	if err != nil {
		t.Fatalf("NewJWTManager: %v", err)
	}
	snapshotSvc := service.NewSnapshotService(snapshotRepo)
	schoolSvc := service.NewSchoolService(snapshotSvc, schoolRepo).WithCache(queryCache, cfg.Cache.QueryTTL)
	facultySvc := service.NewFacultyService(snapshotSvc, schoolRepo, facultyRepo).WithCache(queryCache, cfg.Cache.QueryTTL)
	rankingSvc := service.NewRankingService(snapshotSvc, publicationRepo, facultyRepo).WithCache(queryCache, cfg.Cache.QueryTTL)
	publicationSvc := service.NewPublicationService(snapshotSvc, publicationRepo)
	matchSvc := service.NewMatchService(snapshotSvc, publicationRepo, facultyRepo)
	draftSvc := service.NewDraftService(snapshotSvc, facultyRepo)
	authSvc := service.NewAuthService(userRepo, authStateStore, jwtMgr, cfg.Location, zap.NewNop())
	quotaSvc := service.NewQuotaService(quotaStore, cfg.Location, cfg.Quota.Tier1Daily, cfg.Quota.Tier2Daily)

	r := newRouter(cfg, zap.NewNop(), RouterDeps{
		ReadyChecks: map[string]handler.CheckFunc{
			"mysql": repository.PingMySQL(db),
			"redis": repository.PingRedis(redisClient),
		},
		SnapshotDateFn:     snapshotSvc.LatestSnapshotDate,
		Authenticator:      authSvc,
		RateLimiter:        rateLimiter,
		FilterHandler:      handler.NewFilterHandler(schoolSvc),
		SchoolHandler:      handler.NewSchoolHandler(snapshotSvc, schoolSvc),
		AdvisorHandler:     handler.NewAdvisorHandler(facultySvc),
		RankingHandler:     handler.NewRankingHandler(rankingSvc),
		PublicationHandler: handler.NewPublicationHandler(publicationSvc),
		GenerationHandler:  handler.NewGenerationHandler(matchSvc, draftSvc, cfg.Security.MaxJSONBodyBytes),
		AuthHandler:        handler.NewAuthHandler(authSvc, cfg.Security.MaxJSONBodyBytes).WithQuotaService(quotaSvc),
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

	t.Run("GET /api/v1/rankings supports period, field filter, rankScore=null, and NULL-last sorting", func(t *testing.T) {
		var rankings struct {
			Data service.RankingsDTO `json:"data"`
		}

		// period=all: Alice (2, rank 1), Carol (1, rank 2), Bob (0, rank 3)
		rec := doGet("/api/v1/rankings?period=all")
		if rec.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &rankings); err != nil {
			t.Fatalf("unmarshal rankings: %v", err)
		}
		if rankings.Data.Total != 3 || rankings.Data.Period != "all" || rankings.Data.Dataset != "faculty-snapshot" {
			t.Fatalf("unexpected rankings metadata: %+v", rankings.Data)
		}
		gotIDs := []string{rankings.Data.Items[0].ID, rankings.Data.Items[1].ID, rankings.Data.Items[2].ID}
		wantIDs := []string{"stanford-alice-chen", "mit-carol-wang", "stanford-bob-lee"}
		if !reflect.DeepEqual(gotIDs, wantIDs) {
			t.Errorf("rankings order = %v, want %v", gotIDs, wantIDs)
		}
		for _, item := range rankings.Data.Items {
			if item.RankScore != nil {
				t.Errorf("expected nil rankScore for %s, got %v", item.ID, *item.RankScore)
			}
		}

		// period=recent (2025-2026)
		rec = doGet("/api/v1/rankings?period=recent")
		if rec.Code != http.StatusOK {
			t.Fatalf("recent status = %d, want 200", rec.Code)
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &rankings); err != nil {
			t.Fatalf("unmarshal recent rankings: %v", err)
		}
		if rankings.Data.Period != "recent" || rankings.Data.Items[0].ID != "stanford-alice-chen" {
			t.Errorf("unexpected recent rankings: %+v", rankings.Data)
		}

		// field=自然语言处理 narrows to Alice Chen
		rec = doGet("/api/v1/rankings?field=" + url.QueryEscape("自然语言处理"))
		if err := json.Unmarshal(rec.Body.Bytes(), &rankings); err != nil {
			t.Fatalf("unmarshal NLP rankings: %v", err)
		}
		if rankings.Data.Total != 1 || rankings.Data.Items[0].ID != "stanford-alice-chen" {
			t.Errorf("expected only stanford-alice-chen for 自然语言处理, got %+v", rankings.Data.Items)
		}

		// sort=citations asc & desc both keep Bob (null citations) last
		rec = doGet("/api/v1/rankings?sort=citations&order=asc")
		if err := json.Unmarshal(rec.Body.Bytes(), &rankings); err != nil {
			t.Fatalf("unmarshal citations asc: %v", err)
		}
		gotIDs = []string{rankings.Data.Items[0].ID, rankings.Data.Items[1].ID, rankings.Data.Items[2].ID}
		wantIDs = []string{"stanford-alice-chen", "mit-carol-wang", "stanford-bob-lee"}
		if !reflect.DeepEqual(gotIDs, wantIDs) {
			t.Errorf("citations asc = %v, want %v", gotIDs, wantIDs)
		}

		// sort=rankScore keeps Step 1 base rank order (Alice, Carol, Bob) when all rankScores are null
		rec = doGet("/api/v1/rankings?sort=rankScore")
		if err := json.Unmarshal(rec.Body.Bytes(), &rankings); err != nil {
			t.Fatalf("unmarshal sort=rankScore: %v", err)
		}
		gotIDs = []string{rankings.Data.Items[0].ID, rankings.Data.Items[1].ID, rankings.Data.Items[2].ID}
		wantIDs = []string{"stanford-alice-chen", "mit-carol-wang", "stanford-bob-lee"}
		if !reflect.DeepEqual(gotIDs, wantIDs) {
			t.Errorf("sort=rankScore = %v, want base rank order %v", gotIDs, wantIDs)
		}
	})

	t.Run("GET /api/v1/publications and /api/v1/stats/venues deduplicate co-authored conf/icml/Shared2026", func(t *testing.T) {
		var pubs struct {
			Data service.PublicationListDTO `json:"data"`
		}
		rec := doGet("/api/v1/publications")
		if rec.Code != http.StatusOK {
			t.Fatalf("publications status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &pubs); err != nil {
			t.Fatalf("unmarshal publications: %v", err)
		}
		if pubs.Data.Total != 2 || pubs.Data.Items[0].DBLPKey != "conf/icml/Shared2026" {
			t.Fatalf("unexpected publications: %+v", pubs.Data)
		}
		wantAuthors := []string{"mit-carol-wang", "stanford-alice-chen"}
		if !reflect.DeepEqual(pubs.Data.Items[0].FacultyIDs, wantAuthors) {
			t.Errorf("Shared2026 facultyIds = %v, want %v", pubs.Data.Items[0].FacultyIDs, wantAuthors)
		}

		// School-level venue stats for ICML: 1 distinct paper globally, 1 for mit, 1 for stanford
		var stats struct {
			Data service.VenueStatsDTO `json:"data"`
		}
		rec = doGet("/api/v1/stats/venues?venue=ICML")
		if rec.Code != http.StatusOK {
			t.Fatalf("venue stats status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &stats); err != nil {
			t.Fatalf("unmarshal venue stats: %v", err)
		}
		if stats.Data.DistinctPaperTotal != 1 || stats.Data.Total != 2 {
			t.Fatalf("expected distinctPaperTotal=1 and 2 school rows, got %+v", stats.Data)
		}
		if stats.Data.Items[0].SchoolKey != "mit" || stats.Data.Items[1].SchoolKey != "stanford" {
			t.Errorf("unexpected venue stats school order: %+v", stats.Data.Items)
		}
	})

	t.Run("POST /api/v1/matches and /api/v1/drafts satisfy F19-F22 and S02-S07 against mock MySQL", func(t *testing.T) {
		doPost := func(path, body string) *httptest.ResponseRecorder {
			req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
			req.Host = "127.0.0.1:8080"
			req.Header.Set("Origin", "http://127.0.0.1:8080")
			req.Header.Set("Content-Type", "application/json")
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, req)
			return rec
		}

		// F19: multi-term English match returns related + ACL 2025 paper evidence
		rec := doPost("/api/v1/matches", `{"direction":"natural language processing","summary":""}`)
		if rec.Code != http.StatusOK {
			t.Fatalf("matches status = %d, want 200 (body=%s)", rec.Code, rec.Body.String())
		}
		var matchRes struct {
			Data service.MatchResultDTO `json:"data"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &matchRes); err != nil {
			t.Fatalf("unmarshal matches: %v", err)
		}
		if matchRes.Data.Mode != service.MatchModeSnapshotKeywords || len(matchRes.Data.Items) != 1 {
			t.Fatalf("unexpected match result: %+v", matchRes.Data)
		}
		if matchRes.Data.Items[0].Advisor.ID != "stanford-alice-chen" || matchRes.Data.Items[0].Level != "related" {
			t.Errorf("unexpected item: %+v", matchRes.Data.Items[0])
		}
		if len(matchRes.Data.Items[0].Evidence) != 1 || matchRes.Data.Items[0].Evidence[0].Title != "Mock Language Models" {
			t.Errorf("unexpected evidence: %+v", matchRes.Data.Items[0].Evidence)
		}

		// F20: single term returns limited
		rec = doPost("/api/v1/matches", `{"direction":"自然语言处理"}`)
		if rec.Code != http.StatusOK {
			t.Fatalf("limited match status = %d, want 200", rec.Code)
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &matchRes); err != nil {
			t.Fatalf("unmarshal limited match: %v", err)
		}
		if len(matchRes.Data.Items) != 1 || matchRes.Data.Items[0].Level != "limited" {
			t.Errorf("expected 1 limited match, got %+v", matchRes.Data.Items)
		}

		// F21/F22: draft variants 1 & 2 work independently and differ in subject
		rec1 := doPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","experience":"My research project.","variant":1}`)
		rec2 := doPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","experience":"My research project.","variant":2}`)
		if rec1.Code != http.StatusOK || rec2.Code != http.StatusOK {
			t.Fatalf("draft statuses = %d, %d; want 200, 200", rec1.Code, rec2.Code)
		}
		var d1, d2 struct {
			Data service.DraftResultDTO `json:"data"`
		}
		if err := json.Unmarshal(rec1.Body.Bytes(), &d1); err != nil {
			t.Fatalf("unmarshal d1: %v", err)
		}
		if err := json.Unmarshal(rec2.Body.Bytes(), &d2); err != nil {
			t.Fatalf("unmarshal d2: %v", err)
		}
		if d1.Data.Subject == d2.Data.Subject || !strings.Contains(d1.Data.Body, "Dear Professor Chen,") || !strings.Contains(d2.Data.Body, "My research project.") {
			t.Errorf("unexpected drafts: d1=%+v d2=%+v", d1.Data, d2.Data)
		}

		// S05: extra contact field rejected without echoing
		recBad := doPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","contact":"synthetic-contact"}`)
		if recBad.Code != http.StatusBadRequest || strings.Contains(recBad.Body.String(), "synthetic-contact") {
			t.Errorf("S05 failed: status=%d body=%s", recBad.Code, recBad.Body.String())
		}
	})

	// Scope the pending message lookup to this registration. Never drain another
	// worker's queue or send mail from an HTTP integration test.
	registerAndLogin := func(t *testing.T, email, password, nickname string) service.AuthResultDTO {
		t.Helper()
		post := func(path, body string) *httptest.ResponseRecorder {
			req := httptest.NewRequest(http.MethodPost, "/api/v2/auth/"+path, strings.NewReader(body))
			req.Host = "127.0.0.1:8080"
			req.RemoteAddr = "127.0.0.1:41001"
			req.Header.Set("Origin", "http://127.0.0.1:8080")
			req.Header.Set("Content-Type", "application/json")
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, req)
			return rec
		}
		hash := mailer.AddressHash(email)
		t.Cleanup(func() {
			if err := db.Exec("DELETE FROM mail_outbox WHERE user_id=0 AND recipient_hash=?", hash).Error; err != nil {
				t.Error(err)
			}
			if err := db.Exec("DELETE FROM pending_registrations WHERE email=?", email).Error; err != nil {
				t.Error(err)
			}
		})
		register := fmt.Sprintf(`{"email":%q,"password":%q,"nickname":%q,"captcha":"test-response"}`, email, password, nickname)
		login := fmt.Sprintf(`{"email":%q,"password":%q,"captcha":"test-response"}`, email, password)
		rec := post("register", register)
		var pending struct {
			Data struct {
				Pending bool `json:"pending"`
			} `json:"data"`
		}
		if rec.Code != http.StatusOK || json.Unmarshal(rec.Body.Bytes(), &pending) != nil || !pending.Data.Pending || strings.Contains(rec.Body.String(), "accessToken") || len(rec.Result().Cookies()) != 0 {
			t.Fatalf("expected a pending registration without a session, got status %d", rec.Code)
		}
		var n int64
		if err := db.Model(&model.User{}).Where("email=?", email).Count(&n).Error; err != nil || n != 0 {
			t.Fatalf("account exists before confirmation or lookup failed: count=%d err=%v", n, err)
		}
		if got := post("login", login).Code; got != http.StatusUnauthorized {
			t.Fatalf("unconfirmed login returned %d", got)
		}
		var job mailer.Job
		result := db.Raw(`SELECT id,user_id,business_key,template_type,recipient_hash,key_version,payload_ciphertext
			FROM mail_outbox WHERE user_id=0 AND recipient_hash=? AND status='pending' ORDER BY id DESC LIMIT 1`, hash).Scan(&job)
		if result.Error != nil || result.RowsAffected != 1 || job.TemplateType != mailer.Verify {
			t.Fatalf("registration outbox lookup failed: %v", result.Error)
		}
		message, err := userRepo.Queue.Open(job)
		if err != nil || message.To != email || len(message.Text) != 64 {
			t.Fatal("missing confirmation in the encrypted message")
		}
		confirm := fmt.Sprintf(`{"token":%q}`, message.Text)
		rec = post("register/confirm", confirm)
		if rec.Code != http.StatusOK || strings.Contains(rec.Body.String(), "accessToken") || len(rec.Result().Cookies()) != 0 {
			t.Fatalf("confirmation must create the account without login, status %d", rec.Code)
		}
		if got := post("register/confirm", confirm).Code; got != http.StatusBadRequest {
			t.Fatalf("confirmation replay returned %d", got)
		}
		rec = post("login", login)
		var body struct {
			Data service.AuthResultDTO `json:"data"`
		}
		if rec.Code != http.StatusOK || json.Unmarshal(rec.Body.Bytes(), &body) != nil || len(body.Data.User.PublicID) != 36 || body.Data.AccessToken == "" || body.Data.User.EmailVerifiedAt == nil {
			t.Fatalf("verified login failed, status %d", rec.Code)
		}
		id := body.Data.User.PublicID
		t.Cleanup(func() {
			_ = authStateStore.DeleteUserAuthState(context.Background(), id)
			if err := db.Unscoped().Where("public_id = ?", id).Delete(&model.User{}).Error; err != nil {
				t.Error(err)
			}
		})
		return body.Data
	}

	t.Run("registration requires same origin, captcha and single-use email confirmation", func(t *testing.T) {
		testEmail := fmt.Sprintf("test-%d@example.test", time.Now().UnixNano())
		doAuthPost := func(path, body, origin string) *httptest.ResponseRecorder {
			req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
			req.Host = "127.0.0.1:8080"
			req.RemoteAddr = "127.0.0.1:41001"
			if origin != "" {
				req.Header.Set("Origin", origin)
			}
			req.Header.Set("Content-Type", "application/json")
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, req)
			return rec
		}

		// Cross-origin / missing Origin on auth write routes must be rejected with 403 invalid_origin
		if got := doAuthPost("/api/v1/auth/register", `{"email":"`+testEmail+`","password":"TestPassword123!"}`, "https://evil.example").Code; got != http.StatusForbidden {
			t.Fatalf("cross-origin register status = %d, want 403", got)
		}
		if got := doAuthPost("/api/v1/auth/login", `{"email":"`+testEmail+`","password":"TestPassword123!"}`, "").Code; got != http.StatusForbidden {
			t.Fatalf("missing-origin login status = %d, want 403", got)
		}

		for challenge, want := range map[string]int{"": http.StatusBadRequest, "invalid": http.StatusForbidden} {
			got := doAuthPost("/api/v2/auth/register", fmt.Sprintf(`{"email":%q,"password":"TestPassword123!","captcha":%q}`, testEmail, challenge), "http://127.0.0.1:8080").Code
			if got != want {
				t.Fatalf("invalid challenge returned %d, want %d", got, want)
			}
		}
		verified := registerAndLogin(t, testEmail, "TestPassword123!", "Tester")
		claims, err := jwtMgr.Verify(verified.AccessToken, time.Now())
		if err != nil || claims.Sub != verified.User.PublicID || claims.TokenVersion != 1 || claims.Role != model.UserRoleStudent {
			t.Fatal("unexpected login claims")
		}

		// Duplicate registration returns 409
		recDup := doAuthPost("/api/v1/auth/register", `{"captcha":"test-response","email":"`+testEmail+`","password":"TestPassword123!"}`, "http://127.0.0.1:8080")
		if recDup.Code != http.StatusConflict {
			t.Errorf("duplicate register status = %d, want 409", recDup.Code)
		}

		// Blocking account causes login to return 403 forbidden
		if err := db.Model(&model.User{}).Where("public_id = ?", verified.User.PublicID).Update("status", model.UserStatusBlocked).Error; err != nil {
			t.Fatalf("block test user: %v", err)
		}
		recBlocked := doAuthPost("/api/v1/auth/login", `{"captcha":"test-response","email":"`+testEmail+`","password":"TestPassword123!"}`, "http://127.0.0.1:8080")
		if recBlocked.Code != http.StatusForbidden {
			t.Errorf("blocked user login status = %d, want 403", recBlocked.Code)
		}

		// Soft-deleting account causes login to return 401 unauthorized
		if err := db.Where("public_id = ?", verified.User.PublicID).Delete(&model.User{}).Error; err != nil {
			t.Fatalf("soft delete test user: %v", err)
		}
		recDeleted := doAuthPost("/api/v1/auth/login", `{"captcha":"test-response","email":"`+testEmail+`","password":"TestPassword123!"}`, "http://127.0.0.1:8080")
		if recDeleted.Code != http.StatusUnauthorized {
			t.Errorf("soft-deleted user login status = %d, want 401", recDeleted.Code)
		}
	})

	t.Run("Redis monotonic revocation, RBAC, transactional soft-delete, quota, and rate limit", func(t *testing.T) {
		nonce := time.Now().UnixNano()
		emailA := fmt.Sprintf("test-commit9-a-%d@example.test", nonce)
		emailB := fmt.Sprintf("test-commit9-b-%d@example.test", nonce)
		doReq := func(method, path, body, token string) *httptest.ResponseRecorder {
			req := httptest.NewRequest(method, path, strings.NewReader(body))
			req.Host = "127.0.0.1:8080"
			req.RemoteAddr = "127.0.0.1:41002"
			if method != http.MethodGet {
				req.Header.Set("Origin", "http://127.0.0.1:8080")
			}
			if body != "" {
				req.Header.Set("Content-Type", "application/json")
			}
			if token != "" {
				req.Header.Set("Authorization", "Bearer "+token)
			}
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, req)
			return rec
		}

		// /readyz reports both mysql and redis as ok
		recReady := doReq(http.MethodGet, "/readyz", "", "")
		if recReady.Code != http.StatusOK || !strings.Contains(recReady.Body.String(), `"mysql":"ok"`) || !strings.Contains(recReady.Body.String(), `"redis":"ok"`) {
			t.Fatalf("/readyz unexpected: status=%d body=%s", recReady.Code, recReady.Body.String())
		}

		authA := registerAndLogin(t, emailA, "PasswordA123!", "User A")
		authB := registerAndLogin(t, emailB, "PasswordB123!", "User B")

		// /users/me and /users/me/quota succeed for A
		if got := doReq(http.MethodGet, "/api/v1/users/me", "", authA.AccessToken).Code; got != http.StatusOK {
			t.Fatalf("/users/me status = %d, want 200", got)
		}
		recQuota := doReq(http.MethodGet, "/api/v1/users/me/quota", "", authA.AccessToken)
		if recQuota.Code != http.StatusOK || !strings.Contains(recQuota.Body.String(), `"limit":3`) {
			t.Fatalf("/users/me/quota unexpected: status=%d body=%s", recQuota.Code, recQuota.Body.String())
		}

		// Horizontal & vertical escalation blocked (404)
		if got := doReq(http.MethodGet, "/api/v1/users/"+authB.User.PublicID, "", authA.AccessToken).Code; got != http.StatusNotFound {
			t.Errorf("horizontal escalation status = %d, want 404", got)
		}
		if got := doReq(http.MethodPost, "/api/v1/admin/users/"+authB.User.PublicID+"/status", `{"status":2}`, authA.AccessToken).Code; got != http.StatusNotFound {
			t.Errorf("vertical escalation status = %d, want 404", got)
		}

		// Logout blacklists jti in Redis -> subsequent call returns 401
		if got := doReq(http.MethodPost, "/api/v1/auth/logout", "", authA.AccessToken).Code; got != http.StatusOK {
			t.Fatalf("logout status = %d, want 200", got)
		}
		if got := doReq(http.MethodGet, "/api/v1/users/me", "", authA.AccessToken).Code; got != http.StatusUnauthorized {
			t.Errorf("logged-out token status = %d, want 401", got)
		}

		// Change password increments token_version + writes monotonically to Redis
		if got := doReq(http.MethodPost, "/api/v1/auth/change-password", `{"currentPassword":"PasswordB123!","newPassword":"NewPasswordB456!"}`, authB.AccessToken).Code; got != http.StatusOK {
			t.Fatalf("change-password status = %d, want 200", got)
		}
		// Attempt a stale cache fill with tv=1 against live Redis -> monotonic Lua script rejects it
		_ = authStateStore.SetUserAuthState(context.Background(), authB.User.PublicID, repository.CachedUserAuthState{
			Status:       model.UserStatusActive,
			TokenVersion: 1,
			Role:         model.UserRoleStudent,
		}, 5*time.Minute)
		if got := doReq(http.MethodGet, "/api/v1/users/me", "", authB.AccessToken).Code; got != http.StatusUnauthorized {
			t.Errorf("pre-change-password token after stale Redis fill status = %d, want 401", got)
		}

		// Login with new password -> DELETE /users/me -> re-register same email succeeds
		recLoginB := doReq(http.MethodPost, "/api/v2/auth/login", `{"captcha":"test-response","email":"`+emailB+`","password":"NewPasswordB456!"}`, "")
		if recLoginB.Code != http.StatusOK {
			t.Fatalf("login B after password change status = %d, want 200", recLoginB.Code)
		}
		var loginB struct {
			Data service.AuthResultDTO `json:"data"`
		}
		_ = json.Unmarshal(recLoginB.Body.Bytes(), &loginB)

		if got := doReq(http.MethodDelete, "/api/v1/users/me", "", loginB.Data.AccessToken).Code; got != http.StatusOK {
			t.Fatalf("delete /users/me status = %d, want 200", got)
		}
		if got := doReq(http.MethodGet, "/api/v1/users/me", "", loginB.Data.AccessToken).Code; got != http.StatusUnauthorized {
			t.Errorf("deleted user token status = %d, want 401", got)
		}
		reRegistered := registerAndLogin(t, emailB, "ReRegistered123!", "")
		if reRegistered.User.PublicID == authB.User.PublicID {
			t.Fatal("old identity reused after deletion")
		}

		// Live Redis rate limiter verification (isolated test key)
		rlKey := fmt.Sprintf("test-rl-%d", nonce)
		defer func() {
			_ = redisClient.Del(context.Background(), "jiaoliu:ratelimit:"+rlKey).Err()
		}()
		ok1, _, _, err := rateLimiter.Allow(context.Background(), rlKey, 2, 10*time.Second)
		ok2, _, _, _ := rateLimiter.Allow(context.Background(), rlKey, 2, 10*time.Second)
		ok3, _, _, _ := rateLimiter.Allow(context.Background(), rlKey, 2, 10*time.Second)
		if err != nil || !ok1 || !ok2 || ok3 {
			t.Errorf("RedisRateLimiter Allow sequence = (%v, %v, %v, err=%v), want (true, true, false, nil)", ok1, ok2, ok3, err)
		}

		// Live Redis daily quota Consume + Refund verification
		stConsume, err := quotaSvc.Consume(context.Background(), authA.User.PublicID, model.AIQuotaTierBasic)
		if err != nil || stConsume.Used != 1 || stConsume.Remaining != 2 {
			t.Errorf("live quota Consume = (%+v, %v), want used=1 remaining=2", stConsume, err)
		}
		if err := quotaSvc.Refund(context.Background(), stConsume); err != nil {
			t.Errorf("live quota Refund err = %v", err)
		}
		stAfter, err := quotaSvc.Status(context.Background(), authA.User.PublicID, model.AIQuotaTierBasic)
		if err != nil || stAfter.Used != 0 || stAfter.Remaining != 3 {
			t.Errorf("live quota after Refund = (%+v, %v), want used=0 remaining=3", stAfter, err)
		}
	})
}
