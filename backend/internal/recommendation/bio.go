package recommendation

import (
	"slices"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

type BioPreferences struct {
	Subfields         []string `json:"subfields,omitempty"`
	ModelOrganisms    []string `json:"modelOrganisms,omitempty"`
	BiologicalSystems []string `json:"biologicalSystems,omitempty"`
	ResearchMethods   []string `json:"researchMethods,omitempty"`
	DiseaseFocus      []string `json:"diseaseFocus,omitempty"`
}

func (p BioPreferences) pairs() [][2]any {
	return [][2]any{
		{"subfields", p.Subfields},
		{"model_organisms", p.ModelOrganisms},
		{"biological_systems", p.BiologicalSystems},
		{"research_methods", p.ResearchMethods},
		{"disease_focus", p.DiseaseFocus},
	}
}

func (p BioPreferences) Empty() bool {
	return len(p.Subfields)+len(p.ModelOrganisms)+len(p.BiologicalSystems)+len(p.ResearchMethods)+len(p.DiseaseFocus) == 0
}

func (p BioPreferences) Valid() bool {
	for _, pair := range p.pairs() {
		kind := pair[0].(string)
		values := pair[1].([]string)
		if len(values) > 20 {
			return false
		}
		seen := map[string]bool{}
		for _, v := range values {
			if seen[v] || !d.ValidBioFacet(kind, v) {
				return false
			}
			seen[v] = true
		}
	}
	return true
}

func BioFacetFit(e *d.Entry, p Preferences) float64 {
	if e.Bio == nil || p.Bio == nil || p.Bio.Empty() {
		return Unknown
	}
	total, hits := 0, 0
	for _, pair := range p.Bio.pairs() {
		kind := pair[0].(string)
		want := pair[1].([]string)
		if len(want) == 0 {
			continue
		}
		have := e.Bio.Facets[kind]
		for _, v := range want {
			total++
			if slices.Contains(have, v) {
				hits++
			}
		}
	}
	if total == 0 {
		return Unknown
	}
	return float64(hits) / float64(total)
}

// BioActivity returns Unknown until a full multi-year biology publication ledger exists.
func BioActivity(*d.Entry, int, int) float64 { return Unknown }

func bioDefinition() Definition {
	const formula = "bio.facets.v1"
	layout := commonMetrics(formula)
	layout[2] = metric{} // Profile-selected papers are not a complete publication series.
	layout[3] = metric{} // No comparable citation series in biology exports.
	layout = append(layout, metric{
		id:      "bioFacet",
		formula: formula,
		unit:    "coverage",
		read: func(_ *Engine, e *d.Entry, p Preferences, _ float64) float64 {
			return BioFacetFit(e, p)
		},
	})
	return Definition{
		Name:       "生物学（Biology）",
		Comparable: []string{"semantic", "school"},
		Policy: Policy{
			Formula:    formula,
			Activity:   BioActivity,
			components: layout,
			defaults: map[string][]int{
				"balanced": {50, 10, 15, 25},
				"research": {65, 5, 5, 25},
				"facet":    {35, 5, 10, 50},
			},
		},
	}
}
