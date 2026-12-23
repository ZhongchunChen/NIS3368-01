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
	Topic    func(*d.Entry, Preferences) float64
	Defaults map[string][]int
	Program  func(*d.Entry, Preferences) float64
	Formula  string
	Activity func(*d.Entry, int, int) float64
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
	engine := &Engine{Samples: make([]int, len(Names)), P95: make(Values, len(Names)), Policy: policy, First: window.First, Last: window.Last}
	seen := map[string]bool{}
	groups := make([][]float64, len(Names))
	for i := range c.Entries {
		e := &c.Entries[i]
		if e.Discipline != discipline {
			continue
		}
		v := engine.Observe(e, Preferences{}, Unknown)
		if policy.Program != nil && v[2] >= 0 && e.PersonID != "" {
			if seen[e.PersonID] {
				continue
			}
			seen[e.PersonID] = true
		}
		for _, j := range []int{2, 3} {
			if v[j] >= 0 {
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
	v := Values{research, p.Admission(e), eng.Policy.Activity(e, eng.First, eng.Last), Unknown, p.School(e.School)}
	if eng.Policy.Topic != nil {
		if len(p.Topics) > 0 {
			v[2] = topicActivity(e, eng.First, eng.Last, p.Topics)
		}
		return append(v, eng.Policy.Topic(e, p))
	}
	if eng.Policy.Program != nil {
		v[1] = eng.Policy.Program(e, p)
		return v
	}
	if e.Advisor.Citations != nil && e.Advisor.CitationObservedAt != "" {
		v[3] = float64(*e.Advisor.Citations)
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
	formulas := []string{"common.cosine.v1", "common.admission.v1", eng.Policy.Formula, "common.citations.logp95.v1", "common.school.v1"}
	if mode == "keywords" {
		formulas[0] = "common.keywords.v1"
	}
	units := []string{"similarity", "status", "weightedWorks", "citations", "preference"}
	keys := slices.Clone(Names[:])
	if eng.Policy.Topic != nil {
		keys = eng.Policy.Metrics()
		formulas = append(formulas, "microelectronics.topic.v1")
		units = append(units, "coverage")
	}
	if len(v) != len(keys) {
		return r, false
	}
	if eng.Policy.Program != nil {
		keys[1], keys[3] = "program", ""
		formulas[1] = "math.program.v1"
		units[1], units[2] = "preference", "fractionalWorks"
	}
	parts := make([]Part, len(keys))
	total, used := 0., 0.
	for i, k := range keys {
		if k == "" {
			continue
		}
		total += w[k]
		p := &parts[i]
		p.ID = k
		p.Formula = formulas[i]
		p.Unit = units[i]
		x := v[i]
		if x < 0 || math.IsNaN(x) || math.IsInf(x, 0) {
			p.Missing = "unknown"
			continue
		}
		p.Raw = &v[i]
		if i == 2 || i == 3 {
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
	for i, k := range keys {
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
