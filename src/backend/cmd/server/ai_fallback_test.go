package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/handler"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
)

type memSnapshotStore struct {
	snap model.FacultySnapshot
}

func (m *memSnapshotStore) GetLatestSnapshot(_ context.Context) (*model.FacultySnapshot, error) {
	cp := m.snap
	return &cp, nil
}
func (m *memSnapshotStore) GetSnapshotByDate(_ context.Context, _ time.Time) (*model.FacultySnapshot, error) {
	cp := m.snap
	return &cp, nil
}
func (m *memSnapshotStore) ListSnapshots(_ context.Context) ([]model.FacultySnapshot, error) {
	return []model.FacultySnapshot{m.snap}, nil
}

type memFacultyAndRankingStore struct {
	rows      []repository.FacultyRankingRow
	evidence  map[string][]model.FacultyResearchEvidence
	hydration repository.FacultyHydration
}

func (m *memFacultyAndRankingStore) ListFacultyForRanking(_ context.Context, _ time.Time, _, _ uint16) ([]repository.FacultyRankingRow, map[string][]model.FacultyResearchEvidence, error) {
	return m.rows, m.evidence, nil
}

func (m *memFacultyAndRankingStore) ListFaculty(_ context.Context, filter repository.FacultyFilter) ([]repository.FacultyWithSchool, int64, error) {
	idSet := make(map[string]struct{}, len(filter.IDs))
	for _, id := range filter.IDs {
		idSet[id] = struct{}{}
	}
	out := make([]repository.FacultyWithSchool, 0)
	for _, r := range m.rows {
		if len(idSet) > 0 {
			if _, ok := idSet[r.FacultyID]; !ok {
				continue
			}
		}
		out = append(out, r.FacultyWithSchool)
	}
	return out, int64(len(out)), nil
}

func (m *memFacultyAndRankingStore) GetFacultyByID(_ context.Context, _ time.Time, facultyID string) (*repository.FacultyWithSchool, error) {
	for _, r := range m.rows {
		if r.FacultyID == facultyID {
			cp := r.FacultyWithSchool
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func (m *memFacultyAndRankingStore) HydrateFaculty(_ context.Context, _ time.Time, _ []string) (repository.FacultyHydration, error) {
	return m.hydration, nil
}

type memQuotaStore struct {
	mu   sync.Mutex
	used map[string]int
}

func (m *memQuotaStore) ConsumeQuota(_ context.Context, key string, limit int, _ time.Duration) (int, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	cur := m.used[key]
	if cur >= limit {
		return cur, false, nil
	}
	cur++
	m.used[key] = cur
	return cur, true, nil
}

func (m *memQuotaStore) RefundQuota(_ context.Context, key string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.used[key] > 0 {
		m.used[key]--
	}
	return nil
}

func (m *memQuotaStore) GetQuotaUsed(_ context.Context, key string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.used[key], nil
}

type stubTokenAuth struct {
	validToken string
	user       service.AuthenticatedUser
}

func (s *stubTokenAuth) AuthenticateToken(_ context.Context, rawToken string) (service.AuthenticatedUser, error) {
	if rawToken != s.validToken {
		return service.AuthenticatedUser{}, service.ErrInvalidToken
	}
	return s.user, nil
}

func TestRouterAIIntegrationQuotaAndGracefulOutageFallback(t *testing.T) {
	aiSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Internal-Token") != "internal-secret" {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/internal/v1/match":
			_, _ = w.Write([]byte(`{"data":{"items":[{"advisor_id":"stanford-alice-chen","level":"related","reason":"AI semantic NLP match","evidence":[{"title":"Mock Language Models","year":2025}]}],"mode":"ai-semantic"}}`))
		case "/internal/v1/drafts":
			_, _ = w.Write([]byte(`{"data":{"advisor_id":"stanford-alice-chen","template_id":"first_contact","subject":"Fall 2027 PhD inquiry — NLP","body":"Dear Professor Chen,\n\nAI drafted outreach.\n\nBest regards,\n[Your name]","missing_fields":["target_program"],"mode":"ai-template"}}`))
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer aiSrv.Close()

	loc, _ := time.LoadLocation("Asia/Shanghai")
	snapDate := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	snapSvc := service.NewSnapshotService(&memSnapshotStore{
		snap: model.FacultySnapshot{
			SnapshotDate:        snapDate,
			PublicationYearFrom: 2022,
			PublicationYearTo:   2026,
		},
	})
	alice := model.Faculty{
		SnapshotDate: snapDate,
		FacultyID:    "stanford-alice-chen",
		SchoolKey:    "stanford",
		Name:         "Alice Chen",
		Title:        "Associate Professor",
	}
	evMap := map[string][]model.FacultyResearchEvidence{
		"stanford-alice-chen": {
			{EvidenceKind: model.EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Natural language processing"},
		},
	}
	store := &memFacultyAndRankingStore{
		rows: []repository.FacultyRankingRow{
			{FacultyWithSchool: repository.FacultyWithSchool{Faculty: alice, SchoolNameEN: "Stanford University"}, TotalSnapshotPubs: 1},
		},
		evidence: evMap,
		hydration: repository.FacultyHydration{
			EvidenceByFaculty:   evMap,
			AdmissionsByFaculty: map[string][]model.FacultyAdmissionNotice{},
			PublicationsByFaculty: map[string][]model.Publication{
				"stanford-alice-chen": {
					{DBLPKey: "conf/acl/Chen2025", PublicationYear: 2025, Title: "Mock Language Models", Venue: "ACL"},
				},
			},
		},
	}

	aiClient := service.NewHTTPAIClient(aiSrv.URL, "internal-secret", 2*time.Second)
	quotaStore := &memQuotaStore{used: map[string]int{}}
	quotaSvc := service.NewQuotaService(quotaStore, loc, 2, 10)
	matchSvc := service.NewMatchService(snapSvc, store, store).WithAIClient(aiClient, zap.NewNop())
	draftSvc := service.NewDraftService(snapSvc, store).WithAIClient(aiClient, zap.NewNop())

	cfg := config.Config{
		AppEnv:   "test",
		Timezone: "Asia/Shanghai",
		Location: loc,
		Security: config.SecurityConfig{
			AllowedHosts:     []string{"127.0.0.1:8080"},
			AllowedOrigins:   []string{"http://127.0.0.1:8080"},
			MaxJSONBodyBytes: config.DefaultMaxJSONBodyBytes,
		},
		RateLimit: config.RateLimitConfig{GenerationPerMin: 50, AuthPerMin: 50},
	}

	auth := &stubTokenAuth{
		validToken: "valid-user-jwt",
		user: service.AuthenticatedUser{
			EmailVerified: true,
			PublicID:      "user-pub-1",
			Role:          model.UserRoleStudent,
		},
	}

	r := newRouter(cfg, zap.NewNop(), RouterDeps{
		Authenticator:     auth,
		GenerationHandler: handler.NewGenerationHandler(matchSvc, draftSvc, cfg.Security.MaxJSONBodyBytes).WithQuotaService(quotaSvc, nil, zap.NewNop()),
	})

	doPost := func(path, body, token string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
		req.Host = "127.0.0.1:8080"
		req.Header.Set("Origin", "http://127.0.0.1:8080")
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Request-ID", "req-c14")
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, req)
		return rec
	}

	// 1. Authenticated AI match consumes 1 of 2 daily quota units and returns ai-semantic mode
	rec1 := doPost("/api/v1/matches", `{"direction":"natural language processing"}`, "valid-user-jwt")
	if rec1.Code != http.StatusOK {
		t.Fatalf("AI match status = %d, body = %s", rec1.Code, rec1.Body.String())
	}
	if rec1.Header().Get("X-Quota-Remaining") != "1" {
		t.Errorf("X-Quota-Remaining = %q, want 1", rec1.Header().Get("X-Quota-Remaining"))
	}
	var mRes struct {
		Data service.MatchResultDTO `json:"data"`
	}
	_ = json.Unmarshal(rec1.Body.Bytes(), &mRes)
	if mRes.Data.Mode != service.MatchModeAISemantic {
		t.Errorf("mode = %q, want %q", mRes.Data.Mode, service.MatchModeAISemantic)
	}

	// 1b. Anonymous caller (no Authorization header) is ALSO bounded by IP-scoped daily AI quota
	anon1 := doPost("/api/v1/matches", `{"direction":"natural language processing"}`, "")
	if anon1.Code != http.StatusOK || anon1.Header().Get("X-Quota-Remaining") != "1" {
		t.Fatalf("anon call 1 = status %d remaining %q, want 200 / 1", anon1.Code, anon1.Header().Get("X-Quota-Remaining"))
	}
	anon2 := doPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","experience":"NLP","variant":1}`, "")
	if anon2.Code != http.StatusOK || anon2.Header().Get("X-Quota-Remaining") != "0" {
		t.Fatalf("anon call 2 = status %d remaining %q, want 200 / 0", anon2.Code, anon2.Header().Get("X-Quota-Remaining"))
	}
	anon3 := doPost("/api/v1/matches", `{"direction":"natural language processing"}`, "")
	if anon3.Code != http.StatusTooManyRequests {
		t.Fatalf("anon call 3 after exhausting daily quota = status %d, want 429 (body=%s)", anon3.Code, anon3.Body.String())
	}

	// 2. Stop AI service -> POST /api/v1/drafts falls back cleanly to verified-template AND refunds quota!
	aiSrv.Close()

	recFallback := doPost("/api/v1/drafts", `{"advisorId":"stanford-alice-chen","experience":"NLP","variant":1}`, "valid-user-jwt")
	if recFallback.Code != http.StatusOK {
		t.Fatalf("fallback draft status = %d, body = %s", recFallback.Code, recFallback.Body.String())
	}
	var dRes struct {
		Data service.DraftResultDTO `json:"data"`
	}
	_ = json.Unmarshal(recFallback.Body.Bytes(), &dRes)
	if dRes.Data.Mode != service.DraftModeVerifiedTemplate {
		t.Errorf("fallback draft mode = %q, want %q", dRes.Data.Mode, service.DraftModeVerifiedTemplate)
	}
	st, err := quotaSvc.Status(context.Background(), "user-pub-1", model.AIQuotaTierBasic)
	if err != nil || st.Used != 1 || st.Remaining != 1 {
		t.Errorf("quota after AI-outage fallback should be refunded to used=1 remaining=1, got %+v (err=%v)", st, err)
	}

	// 3. Invalid Bearer token is still rejected with 401
	recBadToken := doPost("/api/v1/matches", `{"direction":"NLP"}`, "revoked-token")
	if recBadToken.Code != http.StatusUnauthorized {
		t.Errorf("invalid token status = %d, want 401", recBadToken.Code)
	}

	// 4. Exhaust remaining quota -> 429 Too Many Requests when AI is enabled
	_, _ = quotaSvc.Consume(context.Background(), "user-pub-1", model.AIQuotaTierBasic)
	recQuotaExceeded := doPost("/api/v1/matches", `{"direction":"NLP"}`, "valid-user-jwt")
	if recQuotaExceeded.Code != http.StatusTooManyRequests {
		t.Errorf("quota exceeded status = %d, want 429 (body=%s)", recQuotaExceeded.Code, recQuotaExceeded.Body.String())
	}

	// 5. Core non-AI routes remain completely unaffected while AI service is stopped
	healthReq := httptest.NewRequest(http.MethodGet, "/api/v1/health", nil)
	healthReq.Host = "127.0.0.1:8080"
	healthRec := httptest.NewRecorder()
	r.ServeHTTP(healthRec, healthReq)
	if healthRec.Code != http.StatusOK {
		t.Errorf("/api/v1/health status = %d while AI is stopped, want 200", healthRec.Code)
	}
}
