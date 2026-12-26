package ops

import "testing"

func TestRankingsPermissionsAndTriggerValidation(t *testing.T) {
	if !allowed("data", "rankings") || !allowed("ops", "rankings") || !allowed("owner", "rankings") {
		t.Fatal("data, ops, and owner roles should access rankings")
	}
	if allowed("support", "rankings") || allowed("accounts", "rankings") || allowed("audit", "rankings") {
		t.Fatal("support, accounts, and audit must not access rankings")
	}

	validCases := []change{
		{Provider: "csrankings", Discipline: "cs", Year: 2026, Mode: "collect"},
		{Provider: "openalex", Discipline: "microelectronics", Year: 2026, Mode: "collect"},
		{Provider: "gras", Discipline: "bio", Year: 2026, Mode: "collect"},
		{Provider: "usnews_grad", Discipline: "cs", Year: 2026, Mode: "csv_import", Body: "school,rank\nMIT,1\n"},
		{Provider: "qs_subject", Discipline: "math", Year: 2026, Mode: "csv_import", Body: "canonical_school_id,rank_display\nmit,51-75\n"},
	}
	for _, tc := range validCases {
		if err := validateRankingTrigger(tc); err != nil {
			t.Fatalf("expected valid %+v, got %v", tc, err)
		}
	}

	invalidCases := []change{
		{Provider: "csrankings", Discipline: "bio", Year: 2026, Mode: "collect"},
		{Provider: "usnews_grad", Discipline: "cs", Year: 2026, Mode: "collect"},
		{Provider: "qs_subject", Discipline: "cs", Year: 2026, Mode: "collect"},
		{Provider: "gras", Discipline: "cs", Year: 2026, Mode: "collect", Body: "school,rank\nMIT,1"},
		{Provider: "usnews_grad", Discipline: "cs", Year: 2026, Mode: "csv_import", Body: ""},
		{Provider: "usnews_grad", Discipline: "cs", Year: 2026, Mode: "csv_import", Body: "foo,bar\n1,2"},
		{Provider: "bogus", Discipline: "cs", Year: 2026, Mode: "collect"},
		{Provider: "gras", Discipline: "cs", Year: 1999, Mode: "collect"},
	}
	for _, tc := range invalidCases {
		if err := validateRankingTrigger(tc); err == nil {
			t.Fatalf("expected invalid trigger to be rejected: %+v", tc)
		}
	}
}
