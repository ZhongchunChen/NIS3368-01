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
	spec, _ := d.Lookup("cs")
	return Registry{"cs": {Name: spec.Name, Policy: Policy{Formula: "cs.activity.v1", Activity: CSActivity}, Comparable: []string{"semantic", "admission", "school"}}}
}

func Registered() Registry {
	reg := CS()
	reg["math"] = mathDefinition()
	reg[d.Micro] = microDefinition()
	reg[d.Bio] = bioDefinition()
	for id, def := range reg {
		spec, _ := d.Lookup(id)
		def.Name = spec.Name
		reg[id] = def
	}
	return reg
}

// Validate prevents an incomplete adapter or mismatched client preset from
// being exposed. Empty slots are deliberately excluded by Policy.Metrics.
func (reg Registry) Validate() error {
	if len(reg) != len(d.IDs()) {
		return fmt.Errorf("unexpected number of recommendation adapters")
	}
	for _, spec := range d.Subjects() {
		def, ok := reg[spec.ID]
		if !ok || def.Name != spec.Name || def.Policy.Formula == "" || def.Policy.Activity == nil {
			return fmt.Errorf("incomplete recommendation adapter for %s", spec.ID)
		}
		keys := def.Policy.Metrics()
		seen := map[string]bool{}
		for _, key := range keys {
			if seen[key] {
				return fmt.Errorf("duplicate metric for %s", spec.ID)
			}
			seen[key] = true
		}
		for _, key := range def.Comparable {
			if !seen[key] {
				return fmt.Errorf("unknown comparable metric for %s", spec.ID)
			}
		}
		presets := def.Policy.Presets()
		if !seen["semantic"] || seen["activity"] != spec.HasActivity ||
			presets["balanced"] == nil || presets["research"] == nil ||
			(spec.HasActivity && presets["activity"] == nil) || (seen["bioFacet"] && presets["facet"] == nil) {
			return fmt.Errorf("inconsistent recommendation capabilities for %s", spec.ID)
		}
		for id, preset := range presets {
			if len(preset) != len(keys) {
				return fmt.Errorf("missing or misaligned %s preset for %s", id, spec.ID)
			}
			sum := 0
			for _, value := range preset {
				if value < 0 || value > 100 {
					return fmt.Errorf("invalid preset for %s", spec.ID)
				}
				sum += value
			}
			if sum != 100 {
				return fmt.Errorf("invalid preset total for %s", spec.ID)
			}
		}
	}
	return nil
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

func (p Policy) Presets() map[string][]int {
	if p.defaults != nil {
		return p.defaults
	}
	return map[string][]int{"balanced": {55, 15, 10, 10, 10}, "research": {80, 5, 5, 5, 5}, "activity": {35, 10, 35, 15, 5}}
}

func (reg Registry) ForSubjects(ids []string) Policy {
	if len(ids) == 1 {
		return reg[ids[0]].Policy
	}
	return Policy{}
}
