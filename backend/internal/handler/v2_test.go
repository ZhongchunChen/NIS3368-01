package handler

import (
	"context"
	"encoding/json"
	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

type fakeRelease struct{ cat *d.Catalog }

func (f fakeRelease) Load(context.Context) (*d.Catalog, error) { return f.cat, nil }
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

type testRetrieval struct{ calls int }

func (m *testRetrieval) RecallV2(ctx context.Context, release, text string, ids []string) (map[string]float64, error) {
	m.calls++
	if text == "bad" {
		return map[string]float64{"outside": 1}, nil
	}
	return map[string]float64{"cs__a": .9, "cs__b": .6}, nil
}
func (m *testRetrieval) ExplainV2(context.Context, string, map[string]string) map[string]string {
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
	status, err := q.Status(context.Background(), "anon:192.0.2.1", 1)
	if err != nil || status.Used != 1 {
		t.Fatal(status, err)
	}
}
