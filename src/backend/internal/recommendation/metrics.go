package recommendation

import d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"

// Slots preserve the order of previously cached scores. An empty slot is not
// advertised or scored (math has no citation series).
type metric struct {
	id, formula, unit string
	logP95            bool
	read              func(*Engine, *d.Entry, Preferences, float64) float64
}

func commonMetrics(formula string) []metric {
	return []metric{
		{"semantic", "common.cosine.v1", "similarity", false, func(_ *Engine, _ *d.Entry, _ Preferences, research float64) float64 { return research }},
		{"admission", "common.admission.v1", "status", false, func(_ *Engine, e *d.Entry, p Preferences, _ float64) float64 { return p.Admission(e) }},
		{"activity", formula, "weightedWorks", true, func(eng *Engine, e *d.Entry, _ Preferences, _ float64) float64 {
			return eng.Policy.Activity(e, eng.First, eng.Last)
		}},
		{"citations", "common.citations.logp95.v1", "citations", true, func(_ *Engine, e *d.Entry, _ Preferences, _ float64) float64 {
			if e.Advisor.Citations != nil && e.Advisor.CitationObservedAt != "" {
				return float64(*e.Advisor.Citations)
			}
			return Unknown
		}},
		{"school", "common.school.v1", "preference", false, func(_ *Engine, e *d.Entry, p Preferences, _ float64) float64 { return p.School(e.School) }},
	}
}

func (p Policy) layout() []metric {
	if p.components != nil {
		return p.components
	}
	return commonMetrics(p.Formula)
}

func (p Policy) Metrics() []string {
	keys := []string{}
	for _, m := range p.layout() {
		if m.id != "" {
			keys = append(keys, m.id)
		}
	}
	return keys
}
