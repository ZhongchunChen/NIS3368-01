package recommendation

import (
	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"math"
	"slices"
)

type MathPreferences struct {
	Track    string `json:"track"`
	Degree   string `json:"degree"`
	Delivery string `json:"delivery"`
}

func (p MathPreferences) Valid() bool {
	return slices.Contains([]string{"", "pure", "applied"}, p.Track) &&
		slices.Contains([]string{"", "phd", "ms"}, p.Degree) &&
		slices.Contains([]string{"", "campus", "online"}, p.Delivery)
}

func ProgramFit(e *d.Entry, p Preferences) float64 {
	if e.Math == nil || p.Math == nil {
		return Unknown
	}
	count, hits := 0., 0.
	for _, pair := range [][2]string{{p.Math.Track, e.Math.Track}, {p.Math.Degree, e.Math.Degree}, {p.Math.Delivery, e.Math.Delivery}} {
		if pair[0] != "" {
			count++
			if pair[0] == pair[1] {
				hits++
			}
		}
	}
	if count == 0 {
		return Unknown
	}
	return hits / count
}

func MathActivity(e *d.Entry, first, last int) float64 {
	if e.Math == nil || e.Math.Role != "core" {
		return Unknown
	}
	total := 0.
	for y := first; y <= last; y++ {
		total += e.Math.AnnualCredit[y] * math.Pow(.9, float64(last-y))
	}
	// Missing attribution is not evidence of zero publications.
	if total == 0 {
		return Unknown
	}
	return total
}

func Registered() Registry {
	reg := CS()
	reg[d.Micro] = microDefinition()
	reg[d.Bio] = bioDefinition()
	const formula = "math.activity.fractional.v1"
	layout := commonMetrics(formula)
	layout[1] = metric{"program", "math.program.v1", "preference", false, func(_ *Engine, e *d.Entry, p Preferences, _ float64) float64 { return ProgramFit(e, p) }}
	layout[2].unit = "fractionalWorks"
	layout[3] = metric{}
	reg["math"] = Definition{Name: "数学", Comparable: []string{"semantic", "school"}, Policy: Policy{
		Formula: formula, Activity: MathActivity, components: layout, byPerson: true,
		defaults: map[string][]int{"balanced": {55, 20, 15, 10}, "research": {80, 10, 5, 5}, "activity": {35, 15, 40, 10}},
	}}
	return reg
}
