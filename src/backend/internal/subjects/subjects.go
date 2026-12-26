// Package subjects describes the subjects supported by this build. The same
// manifest is checked against the independently packaged AI and collector adapters.
package subjects

import (
	_ "embed"
	"encoding/json"
	"slices"
)

type Spec struct {
	ID            string `json:"id"`
	Name          string `json:"name"`
	HasCitations  bool   `json:"hasCitations"`
	HasActivity   bool   `json:"hasActivity"`
	Prefix        string `json:"prefix"`
	Snapshots     string `json:"snapshots"`
	VectorDefault bool   `json:"vectorDefault"`
}

//go:embed subjects.json
var manifest []byte

var specs []Spec

func init() {
	if err := json.Unmarshal(manifest, &specs); err != nil || len(specs) == 0 {
		panic("invalid subject manifest")
	}
	seen := make(map[string]bool)
	for _, s := range specs {
		if s.ID == "" || s.Name == "" || seen[s.ID] {
			panic("missing or duplicate subject")
		}
		seen[s.ID] = true
	}
}

func All() []Spec { return slices.Clone(specs) }

func IDs() []string {
	ids := make([]string, len(specs))
	for i, s := range specs {
		ids[i] = s.ID
	}
	return ids
}
