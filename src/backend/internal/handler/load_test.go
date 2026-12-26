package handler

import (
	"fmt"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
)

// TestCatalogLoad exercises warm handlers and Redis without an upstream model,
// MySQL or gateway. It requires a dedicated disposable Redis instance.
func TestCatalogLoad(t *testing.T) {
	raw := os.Getenv("JL_LOAD_DURATION")
	if raw == "" {
		t.Skip("opt-in load test")
	}
	duration, err := time.ParseDuration(raw)
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if err != nil || duration < time.Second || socket == "" {
		t.Fatal("set JL_LOAD_DURATION and JL_TEST_REDIS_SOCKET")
	}
	client := redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer client.Close()
	reg := r.Registry{}
	cat := &d.Catalog{First: 2022, Last: 2026, ID: "synthetic", Entries: make([]d.Entry, 300000), ByID: make(map[string]*d.Entry, 300000)}
	for j := range 5 {
		reg[fmt.Sprintf("d%d", j)] = r.CS()["cs"]
	}
	for i := range cat.Entries {
		e := &cat.Entries[i]
		e.Discipline = fmt.Sprintf("d%d", i%5)
		e.Advisor.ID = fmt.Sprintf("p%06d", i)
		e.ID = e.Discipline + "__" + e.Advisor.ID
		e.School = fmt.Sprintf("s%d", (i/5)%100)
		e.Advisor.Name = e.Advisor.ID
		e.Advisor.School = e.School
		e.Research = "robotics"
		cat.ByID[e.ID] = e
	}
	h := &V2{Source: fakeRelease{cat}, Registry: reg, Redis: client}
	g := gin.New()
	g.GET("/", h.Advisors)
	g.POST("/", h.Match)
	run := func(i int, match bool) bool {
		school := fmt.Sprintf("s%d", i%100)
		req := httptest.NewRequest("GET", "/?school="+school, nil)
		if match {
			req = httptest.NewRequest("POST", "/", strings.NewReader(fmt.Sprintf(`{"direction":"robotics","filters":{"schoolKeys":["%s"]}}`, school)))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("Cookie", fmt.Sprintf("jl_guest=%048x", i%100))
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, req)
		return w.Code == 200 && strings.Contains(w.Body.String(), "__p")
	}
	start := time.Now()
	if !run(0, false) || !run(0, true) {
		t.Fatal("cold probe failed")
	}
	t.Log("cold pair", time.Since(start))
	var times [2][]time.Duration
	windows := make([][2][]time.Duration, 1+(duration-1)/time.Minute)
	var mu sync.Mutex
	var wg sync.WaitGroup
	failed := 0
	start = time.Now()
	end := start.Add(duration)
	for worker := range 50 {
		wg.Go(func() {
			for n := worker; ; n++ {
				k := 0
				if n%5 == 0 {
					k = 1
				}
				before := time.Now()
				if !before.Before(end) {
					break
				}
				ok := run(n+worker, k == 1)
				elapsed := time.Since(before)
				mu.Lock()
				times[k] = append(times[k], elapsed)
				window := &windows[before.Sub(start)/time.Minute]
				window[k] = append(window[k], elapsed)
				if !ok {
					failed++
				}
				mu.Unlock()
			}
		})
	}
	wg.Wait()
	for minute, window := range windows {
		for i, a := range window {
			if len(a) > 0 {
				slices.Sort(a)
				t.Logf("minute=%d %s n=%d p95=%s", minute+1, []string{"browse", "keyword"}[i], len(a), a[(len(a)*95-1)/100])
			}
		}
	}
	for i, a := range times {
		slices.Sort(a)
		if len(a) == 0 {
			t.Fatal("missing samples")
		}
		t.Logf("%s n=%d p95=%s", []string{"browse", "keyword"}[i], len(a), a[(len(a)*95-1)/100])
	}
	if failed != 0 {
		t.Errorf("failed %d", failed)
	}
}
