package handler

import (
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

func TestV2MultiProviderRankingsAndUserSelection(t *testing.T) {
	cat := &d.Catalog{
		First: 2022, Last: 2026, Date: "2026-12-24", ID: "rank-test", Version: "multi-v2.3",
		Sources: map[string]d.Window{
			"cs":    {First: 2022, Last: 2026, Date: "2026-12-24"},
			d.Micro: {First: 2022, Last: 2026, Date: "2026-12-24", SnapshotID: strings.Repeat("a", 64)},
		},
		ByID: map[string]*d.Entry{},
	}
	csA := d.Entry{
		ID: "cs__a", Discipline: "cs", School: "yale", Rank: 21,
		Rankings: map[string]d.RankingValue{
			"usnews_grad": {Provider: "usnews_grad", EditionYear: 2026, RankMin: 21, RankMax: 21, Display: "21", SubjectLabel: "CS"},
			"csrankings":  {Provider: "csrankings", EditionYear: 2026, RankMin: 35, RankMax: 35, Display: "35", SubjectLabel: "CS"},
		},
	}
	csA.Advisor.ID, csA.Advisor.Name, csA.Advisor.School = "a", "Alice", "Yale University"
	csB := d.Entry{
		ID: "cs__b", Discipline: "cs", School: "mit", Rank: 1,
		Rankings: map[string]d.RankingValue{
			"usnews_grad": {Provider: "usnews_grad", EditionYear: 2026, RankMin: 1, RankMax: 1, Display: "1", SubjectLabel: "CS"},
			"csrankings":  {Provider: "csrankings", EditionYear: 2026, RankMin: 2, RankMax: 2, Display: "2", SubjectLabel: "CS"},
		},
	}
	csB.Advisor.ID, csB.Advisor.Name, csB.Advisor.School = "b", "Bob", "MIT"
	microA := d.Entry{
		ID: d.Micro + "__m1", Discipline: d.Micro, School: "yale", Micro: &d.MicroFeatures{Tier: "both"},
		Rankings: map[string]d.RankingValue{
			"gras": {Provider: "gras", EditionYear: 2026, RankMin: 51, RankMax: 75, Display: "51-75", SubjectLabel: "EE"},
		},
	}
	microA.Advisor.ID, microA.Advisor.Name, microA.Advisor.School = "m1", "Mei", "Yale University"
	microB := d.Entry{
		ID: d.Micro + "__m2", Discipline: d.Micro, School: "mit", Micro: &d.MicroFeatures{Tier: "both"},
		Rankings: map[string]d.RankingValue{
			"gras": {Provider: "gras", EditionYear: 2026, RankMin: 1, RankMax: 1, Display: "1", SubjectLabel: "EE"},
		},
	}
	microB.Advisor.ID, microB.Advisor.Name, microB.Advisor.School = "m2", "Mark", "MIT"

	cat.Entries = []d.Entry{csA, csB, microA, microB}
	for i := range cat.Entries {
		cat.ByID[cat.Entries[i].ID] = &cat.Entries[i]
	}

	h := &V2{Source: fakeRelease{cat}}
	g := gin.New()
	g.GET("/disciplines", h.Disciplines)
	g.GET("/advisors", h.Advisors)

	// 1. /disciplines exposes available providers and per-discipline coverage.
	w := httptest.NewRecorder()
	g.ServeHTTP(w, httptest.NewRequest("GET", "/disciplines", nil))
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"csrankings"`) || !strings.Contains(w.Body.String(), `"gras"`) {
		t.Fatalf("disciplines response missing providers: %d %s", w.Code, w.Body.String())
	}

	// 2. Microelectronics can sort by rank when ranking=gras is selected, returning EE label & 51-75 band.
	w = httptest.NewRecorder()
	g.ServeHTTP(w, httptest.NewRequest("GET", "/advisors?discipline=microelectronics&ranking=gras&sort=rank&order=asc", nil))
	if w.Code != 200 {
		t.Fatalf("micro gras rank sort failed: %d %s", w.Code, w.Body.String())
	}
	var resp struct {
		Data struct {
			Items []struct {
				AppointmentID     string `json:"appointmentId"`
				SchoolRank        int    `json:"schoolRank"`
				SchoolRankDisplay string `json:"schoolRankDisplay"`
				SchoolRankLabel   string `json:"schoolRankLabel"`
			} `json:"items"`
		} `json:"data"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if len(resp.Data.Items) != 2 || resp.Data.Items[0].AppointmentID != "microelectronics__m2" ||
		resp.Data.Items[1].SchoolRankDisplay != "51-75" || resp.Data.Items[1].SchoolRankLabel != "EE" {
		t.Fatalf("unexpected micro ranking items: %+v", resp.Data.Items)
	}

	// 3. ranking=none hides rankings and rejects sort=rank.
	w = httptest.NewRecorder()
	g.ServeHTTP(w, httptest.NewRequest("GET", "/advisors?discipline=cs&ranking=none", nil))
	if w.Code != 200 || strings.Contains(w.Body.String(), `"schoolRank"`) || strings.Contains(w.Body.String(), `"rankings"`) {
		t.Fatalf("ranking=none leaked rankings: %d %s", w.Code, w.Body.String())
	}
	w = httptest.NewRecorder()
	g.ServeHTTP(w, httptest.NewRequest("GET", "/advisors?discipline=cs&ranking=none&sort=rank", nil))
	if w.Code != 400 {
		t.Fatalf("expected 400 for sort=rank with ranking=none, got %d", w.Code)
	}

	// 4. Reject unknown provider or provider unsupported for discipline when sort=rank.
	for _, badURL := range []string{
		"/advisors?discipline=cs&ranking=bogus",
		"/advisors?discipline=microelectronics&ranking=csrankings&sort=rank",
	} {
		w = httptest.NewRecorder()
		g.ServeHTTP(w, httptest.NewRequest("GET", badURL, nil))
		if w.Code != 400 {
			t.Fatalf("%s expected 400, got %d", badURL, w.Code)
		}
	}
}
