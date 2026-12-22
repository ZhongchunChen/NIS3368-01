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
	a := New(c, "cs", Policy{Formula: "cs.activity.v1", Activity: CSActivity})
	if a.P95[2] != math.Log1p(2.8) {
		t.Fatal(a)
	}
	for i := range c.Entries {
		c.Entries[i].Discipline = "fixture"
	}
	b := New(c, "fixture", Policy{Formula: "fixture.activity.v1", Activity: func(e *d.Entry, first, last int) float64 {
		return float64(e.Annual[last]) + 2*.9*float64(e.Annual[last-1])
	}})
	if b.P95[2] != math.Log1p(3.8) {
		t.Fatal(b)
	}
}

func TestMathPolicy(t *testing.T) {
	reg := Registered()
	cat := &d.Catalog{First: 2022, Last: 2026, Sources: map[string]d.Window{"math": {First: 2019, Last: 2025}}}
	for i := range 30 {
		entry := d.Entry{PersonID: string(rune('A' + i)), Discipline: "math", Math: &d.MathFeatures{Role: "core", Track: "pure", Degree: "phd", Delivery: "campus", AnnualCredit: map[int]float64{2019: .25, 2025: .5, 2026: 100}}}
		cat.Entries = append(cat.Entries, entry, entry)
	}
	engines, err := reg.Build(cat)
	if err != nil {
		t.Fatal(err)
	}
	engine := engines["math"]
	row := &cat.Entries[0]
	prefs := Preferences{Math: &MathPreferences{Degree: "phd", Track: "applied"}}
	v := engine.Observe(row, prefs, .8)
	if engine.Samples[2] != 30 || math.Abs(v[2]-(.25*math.Pow(.9, 6)+.5)) > 1e-9 || v[1] != .5 || v[3] != Unknown {
		t.Fatal(v, engine)
	}
	score, ok := engine.Score(v, Weights{"program": 50, "activity": 50}, "structured")
	if !ok || score.Score != 75 || len(score.Parts) != 4 || score.Parts[1].ID != "program" {
		t.Fatal(score)
	}
	cross := reg.ComparableWeights([]string{"cs", "math"}, Weights{"activity": 80, "school": 10, "semantic": 10, "admission": 15})
	if cross["activity"] != 0 || cross["school"] != 10 || cross["admission"] != 0 {
		t.Fatal(cross)
	}
	cat.Entries = cat.Entries[:58]
	small := New(cat, "math", engine.Policy)
	if _, ok := small.Score(v, Weights{"activity": 100}, "structured"); ok {
		t.Fatal("small distribution scored")
	}
	row.Math.AnnualCredit = nil
	if MathActivity(row, 2019, 2025) != Unknown {
		t.Fatal("missing attribution treated as zero")
	}
}
