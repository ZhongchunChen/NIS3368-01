package model

import (
	"encoding/json"
	"net/url"
	"sort"
	"strings"
	"unicode"
)

const (
	DefaultSnapshotMajor  = "计算机科学"
	DefaultSnapshotRegion = "美国"
	AcademicFieldAll      = "全部方向"

	FallbackDirections    = "未收录研究方向"
	FallbackAcademicField = "未收录"
)

// AcademicFieldOrder defines the canonical display and filter order matching
// frontend/server.cjs and frontend/import_faculty.py.
var AcademicFieldOrder = []string{
	"大语言模型",
	"自然语言处理",
	"多模态",
	"人工智能",
}

// AcademicFieldAliases maps UI academic field categories to their matching
// research evidence aliases (aligned with frontend/import_faculty.py).
var AcademicFieldAliases = map[string][]string{
	"大语言模型": {
		"large language model",
		"large language models",
		"foundation model",
		"foundation models",
		"llm",
		"llms",
		"大语言模型",
	},
	"自然语言处理": {
		"natural language",
		"nlp",
		"computational linguistics",
		"自然语言处理",
	},
	"多模态": {
		"multimodal",
		"vision language",
		"vision-language",
		"多模态",
	},
	"人工智能": {
		"artificial intelligence",
		"machine learning",
		"deep learning",
		"人工智能",
		"机器学习",
	},
}

// AdvisorPaperDTO represents a recent paper entry inside AdvisorDTO.
type AdvisorPaperDTO struct {
	// CitationOnly marks display text that has no corresponding indexed title.
	CitationOnly bool    `json:"-"`
	Kind         string  `json:"kind,omitempty"`
	WorkID       string  `json:"workId,omitempty"`
	Title        string  `json:"title"`
	Year         int     `json:"year"`
	URL          *string `json:"url"`
}

// AdvisorAdmissionDTO represents a verified admission notice inside AdvisorDTO.
type AdvisorAdmissionDTO struct {
	Year       int     `json:"year"`
	Degree     string  `json:"degree"`
	YearBasis  string  `json:"yearBasis"`
	Status     string  `json:"status"`
	PlannedMin *int    `json:"plannedMin"`
	PlannedMax *int    `json:"plannedMax"`
	URL        *string `json:"url"`
}

// AdvisorDTO is the strictly whitelisted public advisor projection expected by
// frontend/public/api-client.js and docs/frontend/api.md (T-06 / S09).
// Nullable numeric and URL fields omit `omitempty` so NULL serializes as JSON null,
// never as 0 or empty string.
type AdvisorDTO struct {
	CitationSources    []CitationSourceDTO   `json:"citationSources,omitempty"`
	ID                 string                `json:"id"`
	Name               string                `json:"name"`
	Initials           string                `json:"initials"`
	School             string                `json:"school"`
	College            string                `json:"college"`
	Majors             []string              `json:"majors"`
	Region             string                `json:"region"`
	Directions         string                `json:"directions"`
	AcademicField      string                `json:"academicField"`
	Publications       *int                  `json:"publications"`
	Citations          *int                  `json:"citations"`
	CitationObservedAt string                `json:"citationObservedAt"`
	Paper              string                `json:"paper"`
	PaperYear          *int                  `json:"paperYear"`
	Papers             []AdvisorPaperDTO     `json:"papers"`
	Admissions         []AdvisorAdmissionDTO `json:"admissions"`
	HasProfile         bool                  `json:"hasProfile"`
	OfficialProfile    *string               `json:"officialProfile"`
	PortraitURL        *string               `json:"portraitUrl"`
}

type CitationSourceDTO struct {
	Provider   string  `json:"provider"`
	Total      int     `json:"total"`
	ObservedAt string  `json:"observedAt"`
	URL        *string `json:"url"`
	Status     string  `json:"status"`
}

func citationSources(f Faculty) []CitationSourceDTO {
	var profile struct {
		Metrics map[string]struct {
			Total  *int   `json:"total_citations"`
			Date   string `json:"observed_at"`
			URL    string `json:"url"`
			Status string `json:"status"`
		} `json:"citation_metrics"`
	}
	if len(f.Profile) == 0 || json.Unmarshal(f.Profile, &profile) != nil || profile.Metrics == nil {
		return nil
	}
	items := []CitationSourceDTO{}
	if f.ScholarTotalCitations != nil {
		items = append(items, CitationSourceDTO{"Google Scholar", int(*f.ScholarTotalCitations), FormatDatePtr(f.ScholarObservedAt), SanitizeHTTPSURL(f.ScholarURL), "observed"})
	}
	for _, source := range []struct{ key, label string }{{"openalex", "OpenAlex"}, {"semantic_scholar", "Semantic Scholar"}} {
		m, ok := profile.Metrics[source.key]
		if ok && m.Total != nil && *m.Total >= 0 && (m.Status == "verified" || m.Status == "retained") {
			items = append(items, CitationSourceDTO{source.label, *m.Total, CleanText(m.Date, 10), SanitizeHTTPSURL(&m.URL), m.Status})
		}
	}
	return items
}

// CleanText collapses whitespace runs to single spaces and truncates to maxRunes.
func CleanText(raw string, maxRunes int) string {
	collapsed := strings.Join(strings.Fields(raw), " ")
	if maxRunes <= 0 {
		return ""
	}
	runes := []rune(collapsed)
	if len(runes) <= maxRunes {
		return collapsed
	}
	return string(runes[:maxRunes])
}

// ComputeInitials computes up to 2 uppercase initials from a faculty name.
func ComputeInitials(name string) string {
	words := strings.Fields(name)
	if len(words) == 0 {
		return ""
	}
	var b strings.Builder
	for i := 0; i < len(words) && i < 2; i++ {
		r := []rune(words[i])
		if len(r) > 0 {
			b.WriteRune(unicode.ToUpper(r[0]))
		}
	}
	return b.String()
}

// SanitizeHTTPSURL validates that raw points to a well-formed https:// URL
// without whitespace or embedded userinfo, matching frontend/import_faculty.py.
func SanitizeHTTPSURL(raw *string) *string {
	if raw == nil {
		return nil
	}
	val := *raw
	if val == "" || len(val) > 2048 {
		return nil
	}
	for _, r := range val {
		if unicode.IsSpace(r) {
			return nil
		}
	}
	u, err := url.Parse(val)
	if err != nil {
		return nil
	}
	if u.Scheme != "https" || u.Hostname() == "" || u.User != nil {
		return nil
	}
	clean := val
	return &clean
}

// ClassifyAcademicFields returns all canonical UI field categories matched by
// the given research evidence text.
func ClassifyAcademicFields(searchable string) []string {
	lower := strings.ToLower(searchable)
	matched := make([]string, 0, len(AcademicFieldOrder))
	for _, field := range AcademicFieldOrder {
		aliases := AcademicFieldAliases[field]
		for _, alias := range aliases {
			if containsBoundedAlias(lower, strings.ToLower(alias)) {
				matched = append(matched, field)
				break
			}
		}
	}
	return matched
}

// containsBoundedAlias checks whether needle appears in haystack without an
// immediately adjacent ASCII alphanumeric character [a-z0-9] on either side,
// equivalent to Python's `(?<![a-z0-9])alias(?![a-z0-9])`.
func containsBoundedAlias(haystack, needle string) bool {
	if needle == "" || len(haystack) < len(needle) {
		return false
	}
	offset := 0
	for {
		idx := strings.Index(haystack[offset:], needle)
		if idx < 0 {
			return false
		}
		start := offset + idx
		end := start + len(needle)

		leftOK := start == 0 || !isASCIIAlphaNum(haystack[start-1])
		rightOK := end == len(haystack) || !isASCIIAlphaNum(haystack[end])
		if leftOK && rightOK {
			return true
		}
		offset = start + 1
		if offset >= len(haystack) {
			return false
		}
	}
}

func isASCIIAlphaNum(b byte) bool {
	return (b >= 'a' && b <= 'z') || (b >= '0' && b <= '9')
}

// BuildAdvisorDTO constructs the whitelisted public AdvisorDTO from normalized
// MySQL rows for a single (snapshot_date, faculty_id).
func BuildAdvisorDTO(
	f Faculty,
	schoolName string,
	evidence []FacultyResearchEvidence,
	notices []FacultyAdmissionNotice,
	pubs []Publication,
) AdvisorDTO {
	topics := extractOrderedTopics(evidence)

	directions := FallbackDirections
	if len(topics) > 0 {
		limit := 3
		if len(topics) < limit {
			limit = len(topics)
		}
		directions = strings.Join(topics[:limit], " · ")
	} else {
		for _, e := range evidence {
			if e.EvidenceKind == EvidenceKindResearchStatement || e.EvidenceKind == EvidenceKindCuratedResearch {
				if quote := CleanText(e.EvidenceText, 300); quote != "" {
					directions = quote
					break
				}
			}
		}
	}
	academicField := FallbackAcademicField
	if len(topics) > 0 {
		academicField = topics[0]
	}

	// Deduplicate publications by dblp_key and sort newest first, then dblp_key ascending.
	dedupPubs := deduplicatePublications(pubs)
	sort.Slice(dedupPubs, func(i, j int) bool {
		if dedupPubs[i].PublicationYear != dedupPubs[j].PublicationYear {
			return dedupPubs[i].PublicationYear > dedupPubs[j].PublicationYear
		}
		return dedupPubs[i].DBLPKey < dedupPubs[j].DBLPKey
	})

	var pubCount *int
	if len(dedupPubs) > 0 || f.DBLPIndexedTotal != nil {
		c := 0
		for _, p := range dedupPubs {
			if p.Kind == "" || p.Kind == "published" {
				c++
			}
		}
		pubCount = &c
	}

	recentLimit := 5
	if len(dedupPubs) < recentLimit {
		recentLimit = len(dedupPubs)
	}
	papers := make([]AdvisorPaperDTO, 0, recentLimit)
	for i := 0; i < recentLimit; i++ {
		p := dedupPubs[i]
		papers = append(papers, AdvisorPaperDTO{
			Kind: p.Kind, WorkID: p.DBLPKey, Title: CleanText(p.Title, 512),
			Year: int(p.PublicationYear),
			URL:  SanitizeHTTPSURL(p.URL),
		})
	}

	paperTitle := ""
	var paperYear *int
	if len(papers) > 0 {
		paperTitle = papers[0].Title
		y := papers[0].Year
		paperYear = &y
	}

	// Sort admission notices by source_position ascending.
	sortedNotices := make([]FacultyAdmissionNotice, len(notices))
	copy(sortedNotices, notices)
	sort.Slice(sortedNotices, func(i, j int) bool {
		return sortedNotices[i].SourcePosition < sortedNotices[j].SourcePosition
	})

	admissions := make([]AdvisorAdmissionDTO, 0, len(sortedNotices))
	for _, n := range sortedNotices {
		srcURL := n.SourceURL
		var yearBasis string
		if n.YearBasis != nil {
			yearBasis = CleanText(*n.YearBasis, 40)
		}
		var plannedMin, plannedMax *int
		if n.PlannedMin != nil {
			v := int(*n.PlannedMin)
			plannedMin = &v
		}
		if n.PlannedMax != nil {
			v := int(*n.PlannedMax)
			plannedMax = &v
		}
		admissions = append(admissions, AdvisorAdmissionDTO{
			Year:       int(n.NoticeYear),
			Degree:     CleanText(n.Degree, 30),
			YearBasis:  yearBasis,
			Status:     CleanText(n.Status, 40),
			PlannedMin: plannedMin,
			PlannedMax: plannedMax,
			URL:        SanitizeHTTPSURL(&srcURL),
		})
	}

	var citations *int
	if f.ScholarTotalCitations != nil {
		c := int(*f.ScholarTotalCitations)
		citations = &c
	}

	name := CleanText(f.Name, 255)
	officialProfile := SanitizeHTTPSURL(f.OfficialProfileURL)

	return AdvisorDTO{
		CitationSources:    citationSources(f),
		ID:                 f.FacultyID,
		Name:               name,
		Initials:           ComputeInitials(name),
		School:             CleanText(schoolName, 255),
		College:            "",
		Majors:             []string{DefaultSnapshotMajor},
		Region:             DefaultSnapshotRegion,
		Directions:         directions,
		AcademicField:      academicField,
		Publications:       pubCount,
		Citations:          citations,
		CitationObservedAt: CleanText(FormatDatePtr(f.ScholarObservedAt), 30),
		Paper:              paperTitle,
		PaperYear:          paperYear,
		Papers:             papers,
		Admissions:         admissions,
		HasProfile:         officialProfile != nil,
		OfficialProfile:    officialProfile,
		PortraitURL:        SanitizeHTTPSURL(f.PortraitURL),
	}
}

func extractOrderedTopics(evidence []FacultyResearchEvidence) []string {
	kindPriority := map[string]int{
		EvidenceKindOfficialTopic:  1,
		EvidenceKindPaperTopic:     2,
		EvidenceKindCSRankingsArea: 3,
	}

	var topicRows []FacultyResearchEvidence
	for _, e := range evidence {
		if _, ok := kindPriority[e.EvidenceKind]; ok {
			topicRows = append(topicRows, e)
		}
	}

	sort.Slice(topicRows, func(i, j int) bool {
		pi, pj := kindPriority[topicRows[i].EvidenceKind], kindPriority[topicRows[j].EvidenceKind]
		if pi != pj {
			return pi < pj
		}
		return topicRows[i].SourcePosition < topicRows[j].SourcePosition
	})

	seen := make(map[string]struct{}, len(topicRows))
	topics := make([]string, 0, len(topicRows))
	for _, row := range topicRows {
		label := CleanText(row.EvidenceText, 512)
		if label == "" {
			continue
		}
		if _, exists := seen[label]; !exists {
			seen[label] = struct{}{}
			topics = append(topics, label)
		}
	}
	return topics
}

func deduplicatePublications(pubs []Publication) []Publication {
	if len(pubs) == 0 {
		return nil
	}
	seen := make(map[string]struct{}, len(pubs))
	out := make([]Publication, 0, len(pubs))
	for _, p := range pubs {
		if _, exists := seen[p.DBLPKey]; !exists {
			seen[p.DBLPKey] = struct{}{}
			out = append(out, p)
		}
	}
	return out
}
