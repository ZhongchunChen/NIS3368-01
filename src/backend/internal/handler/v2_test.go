package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
)

type fakeRelease struct{ cat *d.Catalog }

func (f fakeRelease) Load(context.Context) (*d.Catalog, error) { return f.cat, nil }

type failedRelease struct{ err error }

func (f failedRelease) Load(context.Context) (*d.Catalog, error) { return nil, f.err }

func TestCatalogUnavailable(t *testing.T) {
	for _, tc := range []struct {
		err  error
		code string
	}{
		{gorm.ErrRecordNotFound, "no_snapshot"},
		{fmt.Errorf("private database error"), "service_unavailable"},
	} {
		h := V2{Source: failedRelease{tc.err}}
		g := gin.New()
		g.GET("/", h.Disciplines)
		w := httptest.NewRecorder()
		g.ServeHTTP(w, httptest.NewRequest("GET", "/", nil))
		if w.Code != 503 || !strings.Contains(w.Body.String(), `"code":"`+tc.code+`"`) || strings.Contains(w.Body.String(), "private") {
			t.Fatal(w.Code, w.Body.String())
		}
	}
}

func fixtureV2() *V2 {
	cat := &d.Catalog{First: 2022, Last: 2026, ID: "test", Version: "cs-v2.0", ByID: map[string]*d.Entry{}}
	for i, id := range []string{"a", "b"} {
		e := d.Entry{ID: "cs__" + id, Discipline: "cs", Rank: 2 - i, School: id, Research: "robotics"}
		e.Advisor.Name = id
		e.Advisor.ID = id
		e.Advisor.School = id
		cat.Entries = append(cat.Entries, e)
	}
	for i := range cat.Entries {
		e := &cat.Entries[i]
		cat.ByID[e.ID] = e
	}
	return &V2{Source: fakeRelease{cat}}
}

func TestV2Catalog(t *testing.T) {
	h := fixtureV2()
	g := gin.New()
	g.GET("/", h.Advisors)
	for url, status := range map[string]int{"/?page_size=1": 200, "/?id=cs__a&id=cs__a": 400, "/?school=unknown": 400, "/?page_size=51": 400, "/?order=up": 400} {
		w := httptest.NewRecorder()
		g.ServeHTTP(w, httptest.NewRequest("GET", url, nil))
		if w.Code != status || status == 200 && (!strings.Contains(w.Body.String(), "cs__b") || strings.Contains(w.Body.String(), "cs__a") || strings.Contains(w.Body.String(), "robotics")) {
			t.Fatal(url, w.Code, w.Body)
		}
	}
}

func TestV2PartialCatalog(t *testing.T) {
	h := fixtureV2()
	cat := h.Source.(fakeRelease).cat
	cat.Unavailable = map[string]d.SnapshotIssue{d.Bio: d.MissingSnapshot, "math": d.UnreadableSnapshot}
	router := gin.New()
	router.GET("/advisors", h.Advisors)
	router.GET("/disciplines", h.Disciplines)
	router.POST("/matches", h.Match)
	check := func(url, body string, status int, expect string) {
		t.Helper()
		method := "GET"
		if body != "" {
			method = "POST"
		}
		req := httptest.NewRequest(method, url, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		router.ServeHTTP(w, req)
		if w.Code != status || !strings.Contains(w.Body.String(), expect) {
			t.Fatalf("%s %s: %d %s", url, body, w.Code, w.Body)
		}
	}
	check("/disciplines", "", 200, `"id":"cs"`)
	check("/advisors", "", 200, "cs__a")
	check("/advisors?discipline=cs", "", 200, "cs__a")
	check("/advisors?discipline=bio", "", 503, "no_snapshot")
	check("/advisors?discipline=cs&discipline=bio", "", 503, "no_snapshot")
	check("/advisors?discipline=bio&discipline=math", "", 503, "service_unavailable")
	for _, invalid := range []string{"bio", "incorrect", d.Micro} {
		check("/advisors?discipline=bio&discipline="+invalid, "", 400, "invalid_parameter")
	}
	check("/matches", `{"direction":"test","disciplineIds":["bio"]}`, 503, "no_snapshot")
	check("/matches", `{"direction":"test","disciplineIds":["math"]}`, 503, "service_unavailable")
	check("/matches", `{"direction":"test","disciplineIds":["unknown"]}`, 400, "invalid_parameter")

	// The release ID stays stable when only an unavailable source changes.
	next := *cat
	next.Unavailable = map[string]d.SnapshotIssue{d.Bio: d.UnreadableSnapshot}
	h.Source = fakeRelease{&next}
	check("/advisors?discipline=bio", "", 503, "service_unavailable")
}

type testRetrieval struct{ calls int }

func (m *testRetrieval) RecallV2(ctx context.Context, release, text string, ids []string, snapshots map[string]string, requestID string) (map[string]float64, error) {
	m.calls++
	if text == "bad" {
		return map[string]float64{"outside": 1}, nil
	}
	return map[string]float64{"cs__a": .9, "cs__b": .6}, nil
}

func (m *testRetrieval) ExplainV2(context.Context, string, map[string]string, string) map[string]string {
	return map[string]string{"cs__a": "fit", "cs__b": "<script>"}
}

func TestPrivateReorder(t *testing.T) {
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable redis socket")
	}
	client := redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer client.Close()
	ai := &testRetrieval{}
	h := fixtureV2()
	h.Redis = client
	h.AI = ai
	q := service.NewQuotaService(repository.NewRedisQuotaStore(client), time.UTC, 3, 10)
	h.Generation = &GenerationHandler{quota: q}
	g := gin.New()
	core, logs := observer.New(zap.InfoLevel)
	g.Use(middleware.Logger(zap.New(core)))
	g.POST("/matches", h.Match)
	g.POST("/reorder", h.Reorder)
	var cookie *http.Cookie
	post := func(path, body, key string, status int) string {
		req := httptest.NewRequest("POST", path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		if key != "" {
			req.Header.Set("Idempotency-Key", key)
		}
		if cookie != nil {
			req.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, req)
		if w.Code != status {
			t.Fatalf("%d %s", w.Code, w.Body)
		}
		if cookies := w.Result().Cookies(); len(cookies) > 0 {
			cookie = cookies[0]
		}
		return w.Body.String()
	}
	body := `{"direction":"robotics","preferences":{"firstSchools":["b"]}}`
	post("/matches", `{"releaseId":"expired","direction":"robotics"}`, "test-key", 409)
	post("/matches", `{"direction":"robotics","filters":{"degree":"ms","entryYear":2027},"preferences":{"degree":"phd","entryYear":2027}}`, "test-key", 400)
	if ai.calls != 0 || cookie != nil {
		t.Fatal("invalid version or conflicting targets should fail before AI and session creation")
	}
	raw := post("/matches", body, "test-key", 200)
	var got struct{ Data struct{ MatchID string } }
	if json.Unmarshal([]byte(raw), &got) != nil || got.Data.MatchID == "" || !cookie.HttpOnly || !strings.Contains(raw, "fit") {
		t.Fatal(raw)
	}
	if !strings.Contains(post("/matches", body, "test-key", 200), got.Data.MatchID) || ai.calls != 1 {
		t.Fatal("replayed upstream call")
	}
	post("/matches", `{"direction":"other"}`, "test-key", 409)
	reorder := `{"matchId":"` + got.Data.MatchID + `","weights":{"semantic":1,"school":99,"citations":0,"admission":0,"activity":0}}`
	sorted := post("/reorder", reorder, "", 200)
	if strings.Index(sorted, "cs__b") > strings.Index(sorted, "cs__a") {
		t.Fatal(sorted)
	}
	post("/reorder", strings.Replace(reorder, "semantic\":1", "semantic\":0", 1), "", 409)
	cookie = nil
	post("/reorder", reorder, "", 410)
	post("/matches", `{"direction":"bad"}`, "", 200)
	var charged, replayed, keyword int
	for _, entry := range logs.All() {
		fields := entry.ContextMap()
		for _, private := range []string{"robotics", "test-key", got.Data.MatchID, "192.0.2.1", "cs__a", "fit"} {
			if strings.Contains(fmt.Sprint(fields), private) {
				t.Fatalf("private match data in request log: %s", private)
			}
		}
		if fields["match_charged"] == true {
			charged++
			if fields["match_semantic"] != true || fields["match_candidates"] != int64(2) || fields["match_reasons"] != int64(1) {
				t.Fatal(fields)
			}
		}
		if fields["match_keywords"] == true {
			keyword++
		}
		if fields["match_replay"] == true {
			replayed++
		}
	}
	if charged != 1 || replayed != 1 || keyword != 1 {
		t.Errorf("charged %d replay %d keyword %d", charged, replayed, keyword)
	}
	status, err := q.Status(context.Background(), "anon:192.0.2.1", 1)
	if err != nil || status.Used != 1 {
		t.Fatal(status, err)
	}
}

func TestMultiDisciplineRanking(t *testing.T) {
	h := fixtureV2()
	c := h.Source.(fakeRelease).cat
	reg := r.CS()
	reg["history"] = r.Definition{Name: "测试学科", Comparable: []string{"school", "admission"}, Policy: r.Policy{Formula: "fixture.activity.v1", Activity: func(e *d.Entry, first, last int) float64 {
		var n float64
		for y := first; y <= last; y++ {
			n += float64(e.Annual[y]+2*e.Books[y]) * math.Pow(.9, float64(last-y))
		}
		return n
	}}}
	rows := []candidate{}
	for i := 0; i < 80; i++ {
		id := fmt.Sprintf("history__person%d", i)
		e := d.Entry{ID: id, Discipline: "history", Annual: map[int]int{2026: 2}, Books: map[int]int{2025: 1}, School: "college", Research: "archives"}
		e.Advisor.Name = "Case Lee"
		e.Advisor.ID = strings.TrimPrefix(id, "history__")
		c.Entries = append(c.Entries, e)
		c.ByID[e.ID] = &e
	}
	if _, err := r.CS().Build(c); err == nil {
		t.Fatal("unknown policy accepted")
	}
	engines, err := reg.Build(c)
	if err != nil {
		t.Fatal(err)
	}
	dir := &directory{Catalog: c, engines: engines, registry: reg}
	mixed := reg.ComparableWeights([]string{"cs", "history"}, r.Weights{"semantic": 55, "activity": 10, "school": 10})
	if mixed["activity"] != 0 || mixed["semantic"] != 0 || mixed["school"] != 10 {
		t.Fatal(mixed)
	}
	entries := dir.selectEntries(filters{}, nil, []string{"history"})
	if len(entries) != 80 {
		t.Fatal(len(entries))
	}
	for i, e := range entries {
		v := engines[e.Discipline].Observe(e, r.Preferences{}, .9-float64(i)/100)
		if v[2] != 3.8 {
			t.Fatal(v)
		}
		v[4] = 0
		if i == 64 {
			v[4] = 1
		}
		rows = append(rows, candidate{ID: e.ID, Values: v})
	}
	ranked := rank(rows, dir, r.Weights{"semantic": 1, "school": 99}, "semantic")
	if ranked[0].ID != rows[64].ID || len(ranked) != 80 {
		t.Fatal(ranked[0])
	}
	c.ByID[rows[1].ID].PersonID = "same"
	c.ByID[rows[2].ID].PersonID = "same"
	if len(rank(rows, dir, r.Weights{"school": 100}, "structured")) != 79 {
		t.Fatal("person identity not deduplicated")
	}
	h.Registry = reg
	g := gin.New()
	g.POST("/drafts", h.Template)
	w := httptest.NewRecorder()
	req := httptest.NewRequest("POST", "/drafts", strings.NewReader(`{"appointmentId":"history__person1","releaseId":"test","experience":"archives","variant":1}`))
	req.Header.Set("Content-Type", "application/json")
	g.ServeHTTP(w, req)
	if w.Code != 200 || !strings.Contains(w.Body.String(), "archives") || strings.Contains(w.Body.String(), "DBLP") {
		t.Fatal(w.Body)
	}
}

func TestBioEvidenceExcludesUnindexedCitations(t *testing.T) {
	e := &d.Entry{Discipline: d.Bio, Bio: &d.BioFeatures{}}
	e.Advisor.Papers = []model.AdvisorPaperDTO{{Kind: "selection", Title: "Smith et al. 2025", CitationOnly: true}}
	if got := evidence(e); got != "" {
		t.Fatalf("citation-only record would invalidate vector recall: %q", got)
	}
	raw, err := json.Marshal(e.Advisor.Papers[0])
	if err != nil || !strings.Contains(string(raw), "Smith et al. 2025") || strings.Contains(string(raw), "CitationOnly") {
		t.Fatalf("unexpected public citation: %s (%v)", raw, err)
	}
	e.Bio.Facets = map[string][]string{"subfields": {"生态学"}, "model_organisms": {"小鼠"}}
	if got := evidence(e); got != "生态学" {
		t.Fatalf("missing indexed facet: %q", got)
	}
	e.Advisor.Papers = append(e.Advisor.Papers, model.AdvisorPaperDTO{Kind: "selection", Title: "Forest ecology"})
	if got := evidence(e); got != "Forest ecology" {
		t.Fatalf("expected first real title, got %q", got)
	}
}

func TestDirectoryIndexIntersection(t *testing.T) {
	h := fixtureV2()
	g := gin.New()
	g.GET("/", h.Advisors)
	for url, want := range map[string]int{"/?id=cs__a&school=b": 0, "/?id=cs__a&school=a": 1, "/?school=b": 1, "/?school=a&school=b": 2, "/?school=b&degree=phd&entryYear=2027": 0} {
		w := httptest.NewRecorder()
		g.ServeHTTP(w, httptest.NewRequest("GET", url, nil))
		if w.Code != 200 || !strings.Contains(w.Body.String(), fmt.Sprintf(`"total":%d`, want)) {
			t.Error(url, w.Code, w.Body.String())
		}
	}
}

func TestStructuredEvaluationCounts(t *testing.T) {
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable redis socket")
	}
	client := redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer client.Close()
	h := fixtureV2()
	h.Redis = client
	cat := h.Source.(fakeRelease).cat
	for i := 0; i < 120; i++ {
		id := fmt.Sprintf("cs__a_extra%d", i)
		e := d.Entry{ID: id, Discipline: "cs", School: "a", Research: "robotics", Advisor: cat.Entries[0].Advisor}
		cat.Entries = append(cat.Entries, e)
		cat.ByID[id] = &e
	}
	g := gin.New()
	g.POST("/", h.Match)
	w := httptest.NewRecorder()
	req := httptest.NewRequest("POST", "/", strings.NewReader(`{"releaseId":"test","preferences":{"firstSchools":["a"]},"weights":{"semantic":0,"school":100,"activity":0,"admission":0,"citations":0}}`))
	req.Header.Set("Content-Type", "application/json")
	g.ServeHTTP(w, req)
	var res struct {
		Data struct {
			EvaluatedTotal, CandidateCount, Total, FilteredTotal int
			Items                                                []json.RawMessage
		}
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &res) != nil {
		t.Fatal(w.Code, w.Body.String())
	}
	stats := res.Data
	if stats.EvaluatedTotal != 122 || stats.FilteredTotal != 122 || stats.CandidateCount != 100 || stats.Total != 100 || len(stats.Items) != 30 {
		t.Fatalf("unexpected totals %d %d %d %d %d", stats.EvaluatedTotal, stats.FilteredTotal, stats.CandidateCount, stats.Total, len(stats.Items))
	}
	// An alphabetical cut at 100 would exclude the only preferred school.
	w = httptest.NewRecorder()
	req = httptest.NewRequest("POST", "/", strings.NewReader(`{"releaseId":"test","direction":"机器人","preferences":{"firstSchools":["b"]},"weights":{"semantic":1,"school":99,"activity":0,"admission":0,"citations":0}}`))
	req.Header.Set("Content-Type", "application/json")
	g.ServeHTTP(w, req)
	res.Data.Items = nil
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &res) != nil || res.Data.EvaluatedTotal != 122 || res.Data.CandidateCount != 100 || len(res.Data.Items) == 0 || !strings.Contains(string(res.Data.Items[0]), "cs__b") {
		t.Fatalf("keyword ranking: %d %.600s", w.Code, w.Body.String())
	}

}

func TestExplanationBudget(t *testing.T) {
	for _, tc := range []struct {
		timeout time.Duration
		want    bool
	}{{time.Second, false}, {5 * time.Second, true}} {
		ctx, cancel := context.WithTimeout(context.Background(), tc.timeout)
		if explanationFits(ctx) != tc.want {
			t.Errorf("budget %v", tc.timeout)
		}
		cancel()
	}
}

func TestReorderRejectsDisabledDiscipline(t *testing.T) {
	h := fixtureV2()
	g := gin.New()
	g.GET("/", func(c *gin.Context) {
		dir := h.catalog(c)
		s := session{Subjects: []string{"cs", "history"}, Release: dir.ID, Mode: "semantic"}
		s.respond(c, dir, r.Weights{"semantic": 100, "activity": 0, "school": 0, "admission": 0, "citations": 0}, 1)
	})
	w := httptest.NewRecorder()
	g.ServeHTTP(w, httptest.NewRequest("GET", "/", nil))
	if w.Code != 409 {
		t.Fatal(w.Code, w.Body.String())
	}
}

func TestResultStoreFailureDoesNotStartAI(t *testing.T) {
	h := fixtureV2()
	ai := &testRetrieval{}
	h.AI = ai
	h.Redis = redis.NewClient(&redis.Options{Addr: "unused:0"})
	h.Redis.Close()
	g := gin.New()
	g.POST("/matches", h.Match)
	g.GET("/advisors", h.Advisors)
	for _, key := range []string{"", "some-test-key"} {
		req := httptest.NewRequest("POST", "/matches", strings.NewReader(`{"direction":"robotics"}`))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", key)
		w := httptest.NewRecorder()
		g.ServeHTTP(w, req)
		if w.Code != 503 || ai.calls != 0 {
			t.Fatal(w.Code, ai.calls)
		}
	}
	w := httptest.NewRecorder()
	g.ServeHTTP(w, httptest.NewRequest("GET", "/advisors", nil))
	if w.Code != 200 {
		t.Fatal(w.Code)
	}
}

func TestMathMatchAndReorder(t *testing.T) {
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable redis socket")
	}
	h := fixtureV2()
	h.Redis = redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer h.Redis.Close()
	cat := h.Source.(fakeRelease).cat
	for _, track := range []string{"pure", "applied"} {
		e := d.Entry{ID: "math__" + track, Discipline: "math", School: "a", PersonID: "same", Research: "geometry", Math: &d.MathFeatures{Track: track, Degree: "ms", AnnualCredit: map[int]float64{2020: .25}}}
		e.Advisor.ID = track
		cat.Entries = append(cat.Entries, e)
		cat.ByID[e.ID] = &e
	}
	g := gin.New()
	g.POST("/", h.Match)
	g.POST("/template", h.Template)
	g.POST("/reorder", h.Reorder)
	var cookie *http.Cookie
	post := func(path, body string, status int) string {
		req := httptest.NewRequest("POST", path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		if cookie != nil {
			req.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, req)
		if w.Code != status {
			t.Fatalf("%d %s", w.Code, w.Body)
		}
		if cookies := w.Result().Cookies(); len(cookies) > 0 {
			cookie = cookies[0]
		}
		return w.Body.String()
	}
	for _, variant := range []string{"1", "2"} {
		draft := post("/template", `{"appointmentId":"math__pure","releaseId":"test","variant":`+variant+`}`, 200)
		if !strings.Contains(draft, "MS ") || strings.Contains(draft, "PhD") {
			t.Fatal(draft)
		}
	}
	weights := `{"program":100,"school":0,"semantic":0,"activity":0}`
	body := `{"disciplineIds":["math"],"preferences":{"math":{"track":"pure"}},"weights":` + weights + `}`
	post("/", strings.Replace(body, "pure", "fiction", 1), 400)
	post("/", strings.Replace(body, `["math"]`, `["cs","math"]`, 1), 400)
	var response struct {
		Data struct {
			MatchID string
			Items   []struct {
				AppointmentID string
				MatchScore    float64
			}
		}
	}
	raw := post("/", body, 200)
	if json.Unmarshal([]byte(raw), &response) != nil || len(response.Data.Items) != 1 || response.Data.Items[0].AppointmentID != "math__pure" || response.Data.Items[0].MatchScore != 100 || strings.Contains(raw, "annualCredit") {
		t.Fatal(raw)
	}
	post("/reorder", `{"matchId":"`+response.Data.MatchID+`","weights":`+weights+`}`, 200)
	post("/reorder", `{"matchId":"`+response.Data.MatchID+`","weights":{"semantic":0,"admission":100,"citations":0,"school":0,"activity":0}}`, 400)
}

func TestMicroCatalogAndMatch(t *testing.T) {
	h := fixtureV2()
	cat := h.Source.(fakeRelease).cat
	for i := range 32 {
		id := fmt.Sprintf("m%d", i)
		e := d.Entry{ID: d.Micro + "__" + id, Discipline: d.Micro, School: "a", Research: "chips", Fields: []string{"eda"}, Micro: &d.MicroFeatures{Tier: "direct", Published: []d.MicroWork{{Year: 2026, Tags: []string{"eda"}}}}}
		e.Advisor.ID = id
		e.Advisor.Name = id
		e.Advisor.School = "a"
		cat.Entries = append(cat.Entries, e)
		cat.ByID[e.ID] = &e
	}
	g := gin.New()
	g.GET("/", h.Advisors)
	g.POST("/", h.Match)
	g.POST("/reorder", h.Reorder)
	g.POST("/drafts", h.Template)
	var cookie *http.Cookie
	call := func(path, body string, status int) string {
		method := "POST"
		if body == "" {
			method = "GET"
		}
		req := httptest.NewRequest(method, path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		if cookie != nil {
			req.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, req)
		if w.Code != status {
			t.Fatalf("%d %s", w.Code, w.Body)
		}
		if cs := w.Result().Cookies(); len(cs) > 0 {
			cookie = cs[0]
		}
		return w.Body.String()
	}
	for _, key := range []string{"rank", "citations"} {
		call("/?discipline=microelectronics&sort="+key, "", 400)
	}
	raw := call("/?discipline=microelectronics&field=eda&page_size=1", "", 200)
	if strings.Contains(raw, "schoolRank") || strings.Contains(raw, "published") || !strings.Contains(raw, "microelectronics__m0") {
		t.Fatal(raw)
	}
	call("/drafts", `{"appointmentId":"microelectronics__m0","releaseId":"test","variant":1}`, 200)
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable redis socket")
	}
	h.Redis = redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer h.Redis.Close()
	weights := `{"semantic":0,"admission":0,"activity":50,"school":0,"citations":0,"topic":50}`
	body := `{"disciplineIds":["microelectronics"],"preferences":{"topics":["analog","eda"]},"weights":` + weights + `}`
	call("/", strings.Replace(body, "analog", "bad", 1), 400)
	call("/", strings.Replace(body, "microelectronics", "cs", 1), 400)
	var response struct {
		Data struct {
			MatchID string
			Items   []struct{ MatchScore float64 }
		}
	}
	raw = call("/", body, 200)
	if json.Unmarshal([]byte(raw), &response) != nil || len(response.Data.Items) != 30 || response.Data.Items[0].MatchScore != 75 {
		t.Fatal(raw)
	}
	raw = call("/reorder", `{"matchId":"`+response.Data.MatchID+`","weights":`+strings.Replace(weights, `"activity":50`, `"activity":0`, 1)+`}`, 200)
	if !strings.Contains(raw, `"matchScore":50`) {
		t.Fatal(raw)
	}
}

func TestBioCatalogAndMatch(t *testing.T) {
	h := fixtureV2()
	cat := h.Source.(fakeRelease).cat
	cat.Version = "multi-v2.3"
	cat.Sources = map[string]d.Window{
		"cs":  {Date: "2026-12-07", First: 2022, Last: 2026},
		d.Bio: {Date: "2026-12-23", First: 2022, Last: 2026, SnapshotID: strings.Repeat("b", 64)},
	}
	e1 := d.Entry{
		ID: d.Bio + "__stanford-bio-1", Discipline: d.Bio, School: "a",
		Research: "mouse cancer genetics", Fields: []string{"遗传学"},
		Bio: &d.BioFeatures{
			Department: "Department of Biology",
			RoleGroup:  "professorial_or_core",
			Facets:     map[string][]string{"subfields": {"遗传学"}, "model_organisms": {"小鼠"}, "disease_focus": {"肿瘤"}},
			Sources:    []string{"https://biology.stanford.edu/people/alice"},
			PaperScope: "profile_selection",
		},
	}
	e1.Advisor.ID, e1.Advisor.Name, e1.Advisor.School = "stanford-bio-1", "Alice Bio", "a"
	e2 := d.Entry{
		ID: d.Bio + "__uw-bio-1", Discipline: d.Bio, School: "b",
		Research: "zebrafish microscopy", Fields: []string{"神经科学"},
		Bio: &d.BioFeatures{
			Department: "Biology",
			RoleGroup:  "professorial_or_core",
			Facets:     map[string][]string{"subfields": {"神经科学"}, "model_organisms": {"斑马鱼"}, "research_methods": {"显微成像"}},
			Sources:    []string{"https://biology.washington.edu/people/bob"},
			PaperScope: "profile_selection",
		},
	}
	e2.Advisor.ID, e2.Advisor.Name, e2.Advisor.School = "uw-bio-1", "Bob Bio", "b"
	cat.Entries = append(cat.Entries, e1, e2)
	cat.ByID[e1.ID] = &cat.Entries[len(cat.Entries)-2]
	cat.ByID[e2.ID] = &cat.Entries[len(cat.Entries)-1]

	g := gin.New()
	g.GET("/disciplines", h.Disciplines)
	g.GET("/", h.Advisors)
	g.POST("/", h.Match)
	g.POST("/reorder", h.Reorder)
	var cookie *http.Cookie
	call := func(path, body string, status int) string {
		method := "POST"
		if body == "" {
			method = "GET"
		}
		req := httptest.NewRequest(method, path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		if cookie != nil {
			req.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, req)
		if w.Code != status {
			t.Fatalf("%s %d %s", path, w.Code, w.Body)
		}
		if cs := w.Result().Cookies(); len(cs) > 0 {
			cookie = cs[0]
		}
		return w.Body.String()
	}

	disc := call("/disciplines", "", 200)
	if !strings.Contains(disc, `"bioFacet"`) || !strings.Contains(disc, `"hasPublicationActivity":false`) {
		t.Fatal(disc)
	}
	for _, key := range []string{"rank", "citations", "publications"} {
		call("/?discipline=bio&sort="+key, "", 400)
	}
	raw := call("/?discipline=bio&organism=%E5%B0%8F%E9%BC%A0", "", 200)
	if strings.Contains(raw, "schoolRank") || !strings.Contains(raw, "bio__stanford-bio-1") || strings.Contains(raw, "bio__uw-bio-1") {
		t.Fatal(raw)
	}
	call("/?discipline=bio&organism=invalid", "", 400)

	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable redis socket")
	}
	h.Redis = redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer h.Redis.Close()

	weights := `{"semantic":0,"admission":0,"school":0,"bioFacet":100}`
	body := `{"disciplineIds":["bio"],"preferences":{"bio":{"modelOrganisms":["小鼠"],"diseaseFocus":["肿瘤"]}},"weights":` + weights + `}`
	call("/", strings.Replace(body, "小鼠", "未知物种", 1), 400)
	call("/", strings.Replace(body, `"bio"`, `"cs"`, 1), 400)
	var resp struct {
		Data struct {
			MatchID string
			Items   []struct {
				AppointmentID string
				MatchScore    float64
			}
		}
	}
	raw = call("/", body, 200)
	if json.Unmarshal([]byte(raw), &resp) != nil || len(resp.Data.Items) != 2 || resp.Data.Items[0].AppointmentID != "bio__stanford-bio-1" || resp.Data.Items[0].MatchScore != 100 || resp.Data.Items[1].MatchScore != 0 {
		t.Fatal(raw)
	}
	call("/reorder", `{"matchId":"`+resp.Data.MatchID+`","weights":`+weights+`}`, 200)
}
