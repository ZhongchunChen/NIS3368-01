package recommendation

import (
	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"math"
	"testing"
)

func TestMicroPolicy(t *testing.T) {
	c := &d.Catalog{First: 2022, Last: 2026}
	e := d.Entry{Discipline: d.Micro, Fields: []string{"analog"}, Micro: &d.MicroFeatures{Published: []d.MicroWork{
		{Year: 2026, Tags: []string{"analog", "eda"}}, {Year: 2025, Tags: []string{"eda"}}, {Year: 2021, Tags: []string{"eda"}},
	}}}
	for range 30 {
		c.Entries = append(c.Entries, e)
	}
	eng := New(c, d.Micro, Registered()[d.Micro].Policy)
	p := Preferences{Topics: []string{"analog", "digital"}}
	if got := eng.TopicP95(c, p.Topics); got != math.Log1p(1) || eng.P95[2] != math.Log1p(1.85) {
		t.Fatal(got, eng.P95)
	}
	v := eng.Observe(&e, p, .8)
	if v[2] != 1 || v[5] != .5 || v[3] != Unknown {
		t.Fatal(v)
	}
	if topicActivity(&e, 2022, 2026, []string{"eda", "analog"}) != 1.85 {
		t.Fatal("duplicate")
	}
	v[2] = Unknown
	weights := Weights{}
	for i, key := range eng.Policy.Metrics() {
		weights[key] = float64(eng.Policy.Presets()["balanced"][i])
	}
	result, ok := eng.Score(v, weights, "semantic")
	if !ok || math.Abs(result.Score-68.461538) > 1e-5 || result.Coverage != .65 || len(result.Parts) != 6 {
		t.Fatal(result)
	}
	if eng.Observe(&e, Preferences{}, 0)[5] != Unknown {
		t.Fatal("unselected topic")
	}
}
