package ops

import (
	"strings"
	"testing"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

func TestEveryRegisteredSubjectHasOpsQualityAndOverviewQueries(t *testing.T) {
	for _, spec := range discipline.Subjects() {
		q, ok := previousSchools[spec.ID]
		if !ok || !strings.Contains(q, spec.Snapshots) {
			t.Fatalf("previousSchools[%q] missing or does not query %s: %q", spec.ID, spec.Snapshots, q)
		}
		ov, ok := overviewSnapshotsSQL[spec.ID]
		if !ok || !strings.Contains(ov, spec.Snapshots) {
			t.Fatalf("overviewSnapshotsSQL[%q] missing or does not query %s: %q", spec.ID, spec.Snapshots, ov)
		}
	}
}
