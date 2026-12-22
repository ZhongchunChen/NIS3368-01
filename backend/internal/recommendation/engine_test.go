package recommendation

import (
	"math"
	"testing"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

func TestScore(t *testing.T) {
	e := Engine{P95: Values{2: math.Log1p(1) / .6, 3: 1}}
	w := Weights{"semantic": 55, "admission": 15, "activity": 10, "citations": 10, "school": 10}
	for _, test := range []struct{ cit, score, coverage float64 }{{-1, 80, .9}, {0, 72, 1}} {
		r, ok := e.Score(Values{.8, 1, 1, test.cit, .7}, w, "semantic")
		if !ok || math.Abs(r.Score-test.score) > 1e-8 || r.Coverage != test.coverage {
			t.Fatal(r)
		}
	}
	if _, ok := e.Score(Values{-1, 1, 1, 0, 1}, w, "semantic"); ok {
		t.Fatal("missing research")
	}
}

func TestPolicies(t *testing.T) {
	c := &d.Catalog{First: 2022, Last: 2026}
	n := 3
	for range 30 {
		row := d.Entry{Multi: true, Discipline: "cs", Annual: map[int]int{2027: 10, 2026: 2, 2025: 1}}
		row.Advisor.Publications = &n
		c.Entries = append(c.Entries, row)
	}
	a := New(c, "cs", Policy{"cs.activity.v1", CSActivity})
	if a.P95[2] != math.Log1p(2.8) {
		t.Fatal(a)
	}
	for i := range c.Entries {
		c.Entries[i].Discipline = "fixture"
	}
	b := New(c, "fixture", Policy{"fixture.activity.v1", func(e *d.Entry, first, last int) float64 {
		return float64(e.Annual[last]) + 2*.9*float64(e.Annual[last-1])
	}})
	if b.P95[2] != math.Log1p(3.8) {
		t.Fatal(b)
	}
}
