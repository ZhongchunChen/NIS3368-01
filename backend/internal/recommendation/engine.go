// Package recommendation scores observations without I/O or model-generated weights.
package recommendation

import (
	"math"
	"slices"
	"strings"
	"unicode"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

const Unknown = -1

var Names = [5]string{"semantic", "admission", "activity", "citations", "school"}

type Values []float64
type Weights map[string]float64

func (w Weights) Valid() bool {
	return w.ValidFor(Names[:])
}

func (w Weights) ValidFor(names []string) bool {
	if len(w) != len(names) {
		return false
	}
	total := 0.
	for _, k := range names {
		v, ok := w[k]
		if !ok || v < 0 || v > 100 || math.IsNaN(v) {
			return false
		}
		total += v
	}
	return total > 0
}

type Preferences struct {
	Bio    *BioPreferences  `json:"bio,omitempty"`
	Topics []string         `json:"topics,omitempty"`
	Math   *MathPreferences `json:"math,omitempty"`
	Degree string           `json:"degree"`
	Year   int              `json:"entryYear"`
	First  []string         `json:"firstSchools"`
	Other  []string         `json:"otherSchools"`
}

func (p Preferences) Admission(e *d.Entry) float64 {
	if p.Degree == "" || p.Year == 0 {
		return Unknown
	}
	result := float64(Unknown)
	for _, n := range e.Advisor.Admissions {
		if n.Year != p.Year || !strings.EqualFold(n.Degree, p.Degree) || n.YearBasis != "entry" {
			continue
		}
		var v float64
		switch n.Status {
		case "looking", "confirmed_recruiting", "open":
			v = 1
		case "not_recruiting", "closed":
			v = 0
		default:
			continue
		}
		if result >= 0 && v != result {
			return Unknown
		}
		result = v
	}
	return result
}

func (p Preferences) School(key string) float64 {
	switch {
	case slices.Contains(p.First, key):
		return 1
	case slices.Contains(p.Other, key):
		return .7
	case len(p.First)+len(p.Other) == 0:
		return Unknown
	}
	return 0
}

type Policy struct {
	components []metric
	defaults   map[string][]int
	byPerson   bool
	Formula    string
	Activity   func(*d.Entry, int, int) float64
}

func CSActivity(e *d.Entry, first, last int) float64 {
	if !e.Multi || e.Advisor.Publications == nil {
		return Unknown
	}
	total := 0.
	for year := first; year <= last; year++ {
		total += float64(e.Annual[year]) * math.Pow(.8, float64(last-year))
	}
	return total
}

type Engine struct {
	Policy      Policy
	First, Last int
	P95         Values
	Samples     []int
}

func New(c *d.Catalog, discipline string, policy Policy) *Engine {
	window := c.WindowFor(discipline)
	policy.components = policy.layout()
	engine := &Engine{Samples: make([]int, len(policy.components)), P95: make(Values, len(policy.components)), Policy: policy, First: window.First, Last: window.Last}
	seen := map[string]bool{}
	groups := make([][]float64, len(policy.components))
	for i := range c.Entries {
		e := &c.Entries[i]
		if e.Discipline != discipline {
			continue
		}
		v := engine.Observe(e, Preferences{}, Unknown)
		if policy.byPerson && v[2] >= 0 && e.PersonID != "" {
			if seen[e.PersonID] {
				continue
			}
			seen[e.PersonID] = true
		}
		for j, m := range policy.components {
			if m.logP95 && v[j] >= 0 {
				groups[j] = append(groups[j], math.Log1p(v[j]))
			}
		}
	}
	for j, a := range groups {
		engine.Samples[j] = len(a)
		engine.P95[j] = percentile(a)
	}
	return engine
}

func percentile(a []float64) float64 {
	if len(a) < 30 {
		return 0
	}
	slices.Sort(a)
	return a[(len(a)*95-1)/100]
}

func (eng *Engine) Observe(e *d.Entry, p Preferences, research float64) Values {
	layout := eng.Policy.layout()
	v := make(Values, len(layout))
	for i, m := range layout {
		v[i] = Unknown
		if m.read != nil {
			v[i] = m.read(eng, e, p, research)
		}
	}
	return v
}

type Part struct {
	ID           string   `json:"metricId"`
	Formula      string   `json:"formulaId"`
	Unit         string   `json:"unit"`
	Raw          *float64 `json:"rawValue"`
	Value        *float64 `json:"value"`
	Weight       float64  `json:"effectiveWeight"`
	Contribution float64  `json:"contribution"`
	Missing      string   `json:"missingReason,omitempty"`
}

type Result struct {
	Score    float64 `json:"matchScore"`
	Coverage float64 `json:"coverage"`
	Parts    []Part  `json:"scoreBreakdown"`
}

func (eng *Engine) Score(v Values, w Weights, mode string) (r Result, ok bool) {
	layout := eng.Policy.layout()
	if len(v) != len(layout) {
		return r, false
	}
	parts := make([]Part, len(layout))
	total, used := 0., 0.
	for i, m := range layout {
		k := m.id
		if k == "" {
			continue
		}
		total += w[k]
		p := &parts[i]
		p.ID, p.Formula, p.Unit = k, m.formula, m.unit
		if k == "semantic" && mode == "keywords" {
			p.Formula = "common.keywords.v1"
		}
		x := v[i]
		if x < 0 || math.IsNaN(x) || math.IsInf(x, 0) {
			p.Missing = "unknown"
			continue
		}
		p.Raw = &v[i]
		if m.logP95 {
			if len(eng.P95) <= i || eng.P95[i] <= 0 {
				p.Missing = "insufficient_distribution"
				continue
			}
			x = math.Log1p(x) / eng.P95[i]
		}
		x = min(1, x)
		p.Value = &x
		used += w[k]
	}
	if used <= 0 || w["semantic"] > 0 && parts[0].Value == nil {
		return r, false
	}
	r.Coverage = used / total
	for i, m := range layout {
		k := m.id
		if k == "" {
			continue
		}
		p := &parts[i]
		if p.Value != nil {
			p.Weight = w[k] / used
			p.Contribution = 100 * p.Weight * (*p.Value)
			r.Score += p.Contribution
		}
		r.Parts = append(r.Parts, *p)
	}
	r.Score = min(100, r.Score)
	return r, true
}

func Terms(text string) []string {
	fields := strings.FieldsFunc(strings.ToLower(text), func(r rune) bool { return !unicode.IsLetter(r) && !unicode.IsNumber(r) })
	slices.Sort(fields)
	return slices.Compact(fields)
}

func Keywords(e *d.Entry, terms []string) float64 {
	text := e.Research
	for _, p := range e.Advisor.Papers {
		if p.Kind != "other" {
			text += " " + p.Title
		}
	}
	if strings.TrimSpace(text) == "" || len(terms) == 0 {
		return Unknown
	}
	text = strings.ToLower(text)
	matches := 0
	for _, t := range terms {
		if strings.Contains(text, t) {
			matches++
		}
	}
	return float64(matches) / float64(len(terms))
}
