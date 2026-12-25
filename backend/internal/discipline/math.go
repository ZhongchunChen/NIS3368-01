package discipline

import "slices"

type Window struct {
	Date       string `json:"snapshotDate"`
	First      int    `json:"firstYear"`
	Last       int    `json:"lastYear"`
	SnapshotID string `json:"snapshotId,omitempty"`
}

func (c *Catalog) WindowFor(subject string) Window {
	if w, ok := c.Sources[subject]; ok {
		return w
	}
	return Window{Date: c.Date, First: c.First, Last: c.Last}
}

type MathFeatures struct {
	ProgramKey    string          `json:"programKey"`
	ProgramName   string          `json:"programName"`
	Track         string          `json:"track"`
	Degree        string          `json:"degree"`
	Delivery      string          `json:"delivery"`
	Role          string          `json:"role"`
	Eligibility   string          `json:"eligibility"`
	Recruitment   string          `json:"recruitment"`
	SourceURL     string          `json:"sourceUrl"`
	AdmissionsURL string          `json:"admissionsUrl"`
	Scope         string          `json:"scope"`
	AnnualCredit  map[int]float64 `json:"annualCredit,omitempty"`
}

func (c *Catalog) validSource(e *Entry) bool {
	if c.Version == "cs-v2.0" {
		return e.Discipline == "cs" && e.Math == nil && len(c.Sources) == 0
	}
	w, ok := c.Sources[e.Discipline]
	if !ok || w.First < 1900 || w.Last > 2200 || w.Last < w.First || w.Date == "" {
		return false
	}
	if e.Discipline == Micro {
		return e.Micro != nil && len(e.Fields) > 0 && w.Last-w.First == 4 && len(w.SnapshotID) == 64
	}
	if e.Discipline == Bio {
		return e.Bio != nil && w.Last-w.First == 4 && len(w.SnapshotID) == 64
	}
	if e.Discipline != "math" {
		return e.Math == nil
	}
	m := e.Math
	if m == nil || e.PersonID == "" || w.Last-w.First != 6 || len(w.SnapshotID) != 64 || m.ProgramKey == "" ||
		!slices.Contains([]string{"pure", "applied"}, m.Track) || !slices.Contains([]string{"phd", "ms"}, m.Degree) ||
		!slices.Contains([]string{"campus", "online"}, m.Delivery) || !slices.Contains([]string{"openalex_sample", "openalex_query_complete"}, m.Scope) {
		return false
	}
	for y, v := range m.AnnualCredit {
		if m.Role != "core" || y < w.First || y > w.Last || v <= 0 || v > float64(e.Annual[y]) {
			return false
		}
	}
	return true
}
