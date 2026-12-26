package subjects_test

import (
	"regexp"
	"testing"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/subjects"
)

func TestManifestMatchesDisciplineAndRecommendationRegistries(t *testing.T) {
	all := subjects.All()
	if len(all) == 0 {
		t.Fatal("expected non-empty subject manifest")
	}
	ids := subjects.IDs()
	discIDs := discipline.IDs()
	if len(ids) != len(discIDs) {
		t.Fatalf("subjects count %d != discipline count %d", len(ids), len(discIDs))
	}
	reg := recommendation.Registered()
	if err := reg.Validate(); err != nil {
		t.Fatalf("recommendation registry validate: %v", err)
	}

	idPattern := regexp.MustCompile(`^[a-z][a-z0-9_]+$`)
	prefixPattern := regexp.MustCompile(`^[A-Z]+$`)
	tablePattern := regexp.MustCompile(`^[a-z_]+_snapshots$`)
	seenPrefix := map[string]bool{}
	seenTable := map[string]bool{}

	for i, spec := range all {
		if ids[i] != spec.ID || discIDs[i] != spec.ID {
			t.Fatalf("order mismatch at %d: manifest=%s discipline=%s", i, spec.ID, discIDs[i])
		}
		if !idPattern.MatchString(spec.ID) {
			t.Errorf("invalid subject id %q", spec.ID)
		}
		if !prefixPattern.MatchString(spec.Prefix) || seenPrefix[spec.Prefix] {
			t.Errorf("invalid or duplicate prefix %q for %s", spec.Prefix, spec.ID)
		}
		seenPrefix[spec.Prefix] = true
		if !tablePattern.MatchString(spec.Snapshots) || seenTable[spec.Snapshots] {
			t.Errorf("invalid or duplicate snapshot table %q for %s", spec.Snapshots, spec.ID)
		}
		seenTable[spec.Snapshots] = true
		if spec.ID != "cs" && spec.VectorDefault {
			t.Errorf("non-cs subject %s must require explicit vector opt-in", spec.ID)
		}
		if _, ok := discipline.Lookup(spec.ID); !ok {
			t.Errorf("discipline loader missing for %s", spec.ID)
		}
		if def, ok := reg[spec.ID]; !ok || len(def.Policy.Metrics()) == 0 {
			t.Errorf("recommendation policy missing for %s", spec.ID)
		}
	}
}
