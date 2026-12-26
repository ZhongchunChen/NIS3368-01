package model

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

func strPtr(s string) *string { return &s }
func u32Ptr(v uint32) *uint32 { return &v }
func u16Ptr(v uint16) *uint16 { return &v }

func TestIndependentCitationSources(t *testing.T) {
	f := Faculty{Name: "River Doe", Profile: JSONRaw(`{"citation_metrics":{"openalex":{"status":"verified","total_citations":0,"observed_at":"2026-12-21","url":"https://openalex.org/A101"},"semantic_scholar":{"status":"shared_author_id","total_citations":999},"private":{"status":"verified","total_citations":10}}}`)}
	got := BuildAdvisorDTO(f, "Example University", nil, nil, nil)
	if got.Citations != nil || len(got.CitationSources) != 1 || got.CitationSources[0].Total != 0 || got.CitationSources[0].Provider != "OpenAlex" {
		t.Fatalf("incorrect citation projection %+v", got)
	}
}

func TestSanitizeHTTPSURL(t *testing.T) {
	valid := "https://cs.stanford.edu/people/alice?ref=1#bio"
	got := SanitizeHTTPSURL(&valid)
	if got == nil || *got != valid {
		t.Fatalf("SanitizeHTTPSURL(valid) = %v, want %q", got, valid)
	}

	invalidCases := []struct {
		name string
		raw  *string
	}{
		{"nil", nil},
		{"empty", strPtr("")},
		{"http scheme rejected", strPtr("http://example.test/alice")},
		{"javascript scheme rejected", strPtr("javascript:alert(1)")},
		{"credentials in url rejected", strPtr("https://user:pass@example.test/")},
		{"whitespace rejected", strPtr("https://example.test/a b")},
		{"missing host rejected", strPtr("https:///relative/path")},
		{"over 2048 chars rejected", strPtr("https://example.test/" + strings.Repeat("a", 2050))},
	}

	for _, tc := range invalidCases {
		t.Run(tc.name, func(t *testing.T) {
			if got := SanitizeHTTPSURL(tc.raw); got != nil {
				t.Errorf("expected nil for %q, got %q", tc.name, *got)
			}
		})
	}
}

func TestClassifyAcademicFields(t *testing.T) {
	cases := []struct {
		name string
		text string
		want []string
	}{
		{
			name: "NLP exact English",
			text: "Natural language processing and dialogue systems",
			want: []string{"自然语言处理"},
		},
		{
			name: "LLM and AI",
			text: "Large language models, foundation models, and machine learning",
			want: []string{"大语言模型", "人工智能"},
		},
		{
			name: "multimodal Chinese and English",
			text: "vision-language alignment and 多模态 learning",
			want: []string{"多模态"},
		},
		{
			name: "boundary prevents partial alphanumeric false positives",
			text: "anlp myllm2 supernlp3",
			want: []string{},
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := ClassifyAcademicFields(tc.text)
			if len(got) != len(tc.want) {
				t.Fatalf("got %v, want %v", got, tc.want)
			}
			for i := range got {
				if got[i] != tc.want[i] {
					t.Errorf("got[%d] = %q, want %q", i, got[i], tc.want[i])
				}
			}
		})
	}
}

func TestBuildAdvisorDTO_NullSafetyAndWhitelisting(t *testing.T) {
	observed := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)

	t.Run("populated faculty with deduped papers and admission notice", func(t *testing.T) {
		f := Faculty{
			FacultyID:             "stanford-alice-chen",
			SchoolKey:             "stanford",
			Name:                  "Alice   Chen",
			OfficialProfileURL:    strPtr("https://example.test/stanford/alice"),
			PortraitURL:           strPtr("http://insecure.example.test/alice.png"),
			DBLPIndexedTotal:      u32Ptr(18),
			ScholarTotalCitations: u32Ptr(1200),
			ScholarObservedAt:     &observed,
			Profile:               JSONRaw(`{"secret_internal":"must-not-leak"}`),
		}
		evidence := []FacultyResearchEvidence{
			{EvidenceKind: EvidenceKindCSRankingsArea, SourcePosition: 1, EvidenceText: "NLP"},
			{EvidenceKind: EvidenceKindOfficialTopic, SourcePosition: 1, EvidenceText: "Natural language processing"},
			{EvidenceKind: EvidenceKindResearchStatement, SourcePosition: 1, EvidenceText: "Ignored for topics list"},
		}
		notices := []FacultyAdmissionNotice{
			{
				SourcePosition: 1,
				NoticeYear:     2027,
				YearBasis:      strPtr("entry"),
				Degree:         "PhD",
				Status:         "looking",
				PlannedMin:     nil,
				PlannedMax:     u16Ptr(2),
				SourceURL:      "https://example.test/stanford/alice",
			},
		}
		pubs := []Publication{
			{DBLPKey: "conf/acl/Chen2025", PublicationYear: 2025, Title: "Mock Language Models", URL: strPtr("https://example.test/papers/acl-2025")},
			{DBLPKey: "conf/icml/Shared2026", PublicationYear: 2026, Title: "Mock Shared Learning", URL: strPtr("https://example.test/papers/icml-2026")},
			{DBLPKey: "conf/icml/Shared2026", PublicationYear: 2026, Title: "Duplicate Key Should Dedupe", URL: strPtr("https://example.test/papers/dup")},
		}

		dto := BuildAdvisorDTO(f, "Stanford University", evidence, notices, pubs)

		if dto.Name != "Alice Chen" || dto.Initials != "AC" {
			t.Errorf("Name=%q Initials=%q, want Alice Chen / AC", dto.Name, dto.Initials)
		}
		if dto.Directions != "Natural language processing · NLP" {
			t.Errorf("Directions = %q, want 'Natural language processing · NLP'", dto.Directions)
		}
		if dto.Publications == nil || *dto.Publications != 2 {
			t.Errorf("Publications = %v, want 2", dto.Publications)
		}
		if dto.Citations == nil || *dto.Citations != 1200 {
			t.Errorf("Citations = %v, want 1200", dto.Citations)
		}
		if dto.PortraitURL != nil {
			t.Errorf("expected insecure http portraitUrl to sanitize to nil, got %q", *dto.PortraitURL)
		}
		if !dto.HasProfile || dto.OfficialProfile == nil {
			t.Errorf("expected valid https officialProfile")
		}
		if dto.Paper != "Mock Shared Learning" || dto.PaperYear == nil || *dto.PaperYear != 2026 {
			t.Errorf("unexpected newest paper: %q (%v)", dto.Paper, dto.PaperYear)
		}

		raw, err := json.Marshal(dto)
		if err != nil {
			t.Fatalf("marshal dto: %v", err)
		}
		jsonStr := string(raw)
		if strings.Contains(jsonStr, "secret_internal") || strings.Contains(jsonStr, `"tags"`) || strings.Contains(jsonStr, `"outreach"`) {
			t.Fatalf("internal fields leaked in AdvisorDTO JSON: %s", jsonStr)
		}
		if !strings.Contains(jsonStr, `"plannedMin":null`) {
			t.Errorf("expected plannedMin:null in JSON: %s", jsonStr)
		}
	})

	t.Run("missing scholar and dblp metrics stay JSON null, never 0", func(t *testing.T) {
		f := Faculty{
			FacultyID: "stanford-bob-lee",
			Name:      "Bob Lee",
		}
		dto := BuildAdvisorDTO(f, "Stanford University", nil, nil, nil)

		raw, err := json.Marshal(dto)
		if err != nil {
			t.Fatalf("marshal dto: %v", err)
		}
		jsonStr := string(raw)
		for _, expected := range []string{
			`"publications":null`,
			`"citations":null`,
			`"paperYear":null`,
			`"officialProfile":null`,
			`"portraitUrl":null`,
			`"papers":[]`,
			`"admissions":[]`,
		} {
			if !strings.Contains(jsonStr, expected) {
				t.Errorf("expected %s in JSON, got %s", expected, jsonStr)
			}
		}
		if dto.Directions != FallbackDirections || dto.AcademicField != FallbackAcademicField {
			t.Errorf("unexpected fallbacks: directions=%q field=%q", dto.Directions, dto.AcademicField)
		}
	})
}

func TestUserJSON_NeverExposesInternalIDOrSecrets(t *testing.T) {
	u := User{
		ID:           42,
		PublicID:     "11111111-1111-4111-8111-111111111111",
		Email:        "student@example.test",
		PasswordHash: "$2b$10$secret-bcrypt-hash",
		TokenVersion: 3,
		LastLoginIP:  "127.0.0.1",
	}

	raw, err := json.Marshal(u)
	if err != nil {
		t.Fatalf("marshal user: %v", err)
	}
	var m map[string]any
	if err := json.Unmarshal(raw, &m); err != nil {
		t.Fatalf("unmarshal user map: %v", err)
	}
	for _, forbidden := range []string{"id", "ID", "password_hash", "PasswordHash", "token_version", "last_login_ip", "deleted_at"} {
		if _, exists := m[forbidden]; exists {
			t.Errorf("forbidden field %q exposed in User JSON: %s", forbidden, string(raw))
		}
	}
	if m["public_id"] != u.PublicID {
		t.Errorf("public_id = %v, want %q", m["public_id"], u.PublicID)
	}
}

func TestJSONRaw_ScanAndValue(t *testing.T) {
	var j JSONRaw
	if err := j.Scan([]byte(`{"ok":true}`)); err != nil {
		t.Fatalf("Scan bytes: %v", err)
	}
	v, err := j.Value()
	if err != nil || v != `{"ok":true}` {
		t.Fatalf("Value() = (%v, %v), want {\"ok\":true}", v, err)
	}

	if err := j.Scan(nil); err != nil {
		t.Fatalf("Scan nil: %v", err)
	}
	v, err = j.Value()
	if err != nil || v != nil {
		t.Fatalf("Value() after nil Scan = (%v, %v), want (nil, nil)", v, err)
	}
}

func TestMultiSourceCount(t *testing.T) {
	pubs := []Publication{{DBLPKey: "work:a", Kind: "preprint"}, {DBLPKey: "work:b", Kind: "published"}, {DBLPKey: "work:c", Kind: "other"}}
	got := BuildAdvisorDTO(Faculty{}, "Test", nil, nil, pubs)
	if *got.Publications != 1 || len(got.Papers) != 3 || got.Papers[0].Kind != "preprint" {
		t.Fatal(got)
	}
}
