package recommendation

import (
	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"math"
	"slices"
)

func microActivity(e *d.Entry, first, last int) float64 { return topicActivity(e, first, last, nil) }
func topicActivity(e *d.Entry, first, last int, topics []string) float64 {
	if e.Micro == nil || len(e.Micro.Published) == 0 {
		return Unknown
	}
	total := 0.
	for _, work := range e.Micro.Published {
		if work.Year < first || work.Year > last || len(work.Tags) == 0 {
			continue
		}
		if len(topics) == 0 || slices.ContainsFunc(work.Tags, func(t string) bool { return slices.Contains(topics, t) }) {
			total += math.Pow(.85, float64(last-work.Year))
		}
	}
	return total
}

func topicFit(e *d.Entry, p Preferences) float64 {
	if len(p.Topics) == 0 || len(e.Fields) == 0 {
		return Unknown
	}
	hits := 0
	for _, t := range p.Topics {
		if slices.Contains(e.Fields, t) {
			hits++
		}
	}
	return float64(hits) / float64(len(p.Topics))
}

// Use the same subject-wide denominator for every candidate and subsequent reorders.
func (eng *Engine) TopicP95(c *d.Catalog, topics []string) float64 {
	var values []float64
	for i := range c.Entries {
		e := &c.Entries[i]
		if e.Discipline != d.Micro {
			continue
		}
		if x := topicActivity(e, eng.First, eng.Last, topics); x >= 0 {
			values = append(values, math.Log1p(x))
		}
	}
	return percentile(values)
}

func microDefinition() Definition {
	const formula = "microelectronics.activity.v1"
	layout := commonMetrics(formula)
	layout[2].read = func(eng *Engine, e *d.Entry, p Preferences, _ float64) float64 {
		return topicActivity(e, eng.First, eng.Last, p.Topics)
	}
	layout[3].read = nil // No comparable series until citation coverage is measured.
	layout = append(layout, metric{"topic", "microelectronics.topic.v1", "coverage", false, func(_ *Engine, e *d.Entry, p Preferences, _ float64) float64 { return topicFit(e, p) }})
	return Definition{Name: "微电子（Microelectronics）", Comparable: []string{"semantic", "school"},
		Policy: Policy{Formula: formula, Activity: microActivity, components: layout,
			defaults: map[string][]int{"balanced": {40, 10, 15, 5, 5, 25}, "research": {60, 5, 5, 0, 0, 30}, "activity": {25, 5, 45, 0, 5, 20}}}}
}
