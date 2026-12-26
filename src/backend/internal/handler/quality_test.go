package handler

import (
	"cmp"
	"fmt"
	"math"
	"math/rand/v2"
	"slices"
	"testing"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
)

// This diagnostic measures truncation against exhaustive scoring, not human relevance.
// Each synthetic profile is a new population with independent observations.
func TestRecallSensitivity(t *testing.T) {
	rng := rand.New(rand.NewPCG(1221, 2026))
	dir := &directory{Catalog: &d.Catalog{ByID: map[string]*d.Entry{}}, engines: r.Engines{"cs": &r.Engine{
		Policy: r.CS()["cs"].Policy, P95: r.Values{2: math.Log1p(50), 3: math.Log1p(500)}}}}
	for i := range 500 {
		id := fmt.Sprintf("cs__%04d", i)
		dir.ByID[id] = &d.Entry{Discipline: "cs", ID: id}
	}
	for _, preset := range []struct {
		name   string
		values [5]float64
	}{
		{"balanced", [5]float64{55, 15, 10, 10, 10}},
		{"research", [5]float64{80, 5, 5, 5, 5}},
		{"activity", [5]float64{35, 10, 35, 15, 5}},
		{"school", [5]float64{10, 0, 0, 0, 90}},
	} {
		w := r.Weights{}
		for i, k := range r.Names {
			w[k] = preset.values[i]
		}
		var totals [4]float64
		const profiles = 32
		for range profiles {
			rows := make([]candidate, 500)
			for i := range rows {
				rows[i] = candidate{ID: fmt.Sprintf("cs__%04d", i), Values: r.Values{rng.Float64(), float64(rng.IntN(2)), float64(rng.IntN(51)), float64(rng.IntN(501)), 0}}
				if rng.IntN(20) == 0 {
					rows[i].Values[4] = 1
				}
			}
			orderBy := func(k int) []candidate {
				out := slices.Clone(rows)
				slices.SortFunc(out, func(a, b candidate) int {
					return cmp.Or(cmp.Compare(b.Values[k], a.Values[k]), cmp.Compare(b.Values[0], a.Values[0]), cmp.Compare(a.ID, b.ID))
				})
				return out
			}
			semantic := orderBy(0)
			reference := rank(rows, dir, w, "semantic")
			mixed := slices.Clone(semantic[:60])
			seen := map[string]bool{}
			for _, row := range mixed {
				seen[row.ID] = true
			}
			for _, k := range []int{4, 2, 1, 3} {
				added := 0
				for _, row := range orderBy(k) {
					if seen[row.ID] {
						continue
					}
					mixed = append(mixed, row)
					seen[row.ID] = true
					added++
					if added == 10 {
						break
					}
				}
			}
			for j, cohort := range [][]candidate{semantic[:50], semantic[:100], semantic[:200], mixed} {
				result := rank(cohort, dir, w, "semantic")
				if len(result) != len(cohort) {
					t.Fatal("incomplete candidate scoring")
				}
				for _, item := range reference[:10] {
					if slices.ContainsFunc(result[:10], func(a ranked) bool { return a.ID == item.ID }) {
						totals[j]++
					}
				}
			}
		}
		for i := range totals {
			totals[i] /= profiles * 10
		}
		if totals[0] > totals[1] || totals[1] > totals[2] {
			t.Fatal("non-monotonic nested retrieval")
		}
		t.Logf("%s recall@10 against full scoring: k50=%.3f k100=%.3f k200=%.3f mixed100=%.3f", preset.name, totals[0], totals[1], totals[2], totals[3])
	}
}
