package recommendation

import (
	"fmt"
	"slices"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

// Definition binds trusted Go calculators to a discipline. Only explicitly
// calibrated metrics can participate in a cross-discipline score.
type Definition struct {
	Name       string
	Policy     Policy
	Comparable []string
}

type Registry map[string]Definition

func CS() Registry {
	return Registry{"cs": {Name: "计算机科学", Policy: Policy{Formula: "cs.activity.v1", Activity: CSActivity}, Comparable: []string{"semantic", "admission", "school"}}}
}

type Engines map[string]*Engine

func (reg Registry) Build(c *d.Catalog) (Engines, error) {
	engines := Engines{}
	for i := range c.Entries {
		id := c.Entries[i].Discipline
		if engines[id] != nil {
			continue
		}
		def, ok := reg[id]
		if !ok || def.Policy.Activity == nil || def.Policy.Formula == "" {
			return nil, fmt.Errorf("unsupported discipline %q", id)
		}
		engines[id] = New(c, id, def.Policy)
	}
	return engines, nil
}

func (reg Registry) ComparableWeights(ids []string, w Weights) Weights {
	if len(ids) <= 1 {
		return w
	}
	out := Weights{}
	for key, weight := range w {
		for _, id := range ids {
			if !slices.Contains(reg[id].Comparable, key) {
				weight = 0
				break
			}
		}
		out[key] = weight
	}
	return out
}
