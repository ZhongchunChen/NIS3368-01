package service

import (
	"context"
	"errors"
	"regexp"
	"sort"
	"strings"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

const (
	MatchModeSnapshotKeywords = "snapshot-keywords"
	maxMatchResults           = 30
)

var ErrEmptyProfile = errors.New("research direction or project summary is required")

var englishWordPattern = regexp.MustCompile(`[a-z][a-z-]{2,}`)

var matchStopWords = map[string]struct{}{
	"the":      {},
	"and":      {},
	"for":      {},
	"with":     {},
	"from":     {},
	"using":    {},
	"research": {},
	"project":  {},
}

// MatchInput holds validated fields for POST /api/v1/matches.
type MatchInput struct {
	Direction string
	Summary   string
}

// MatchEvidenceDTO is a supporting paper reference inside a match result.
type MatchEvidenceDTO struct {
	Title string `json:"title"`
	Year  int    `json:"year"`
}

// MatchItemDTO represents one matched advisor with level, rationale, and evidence.
type MatchItemDTO struct {
	Advisor  model.AdvisorDTO   `json:"advisor"`
	Level    string             `json:"level"`
	Reason   string             `json:"reason"`
	Evidence []MatchEvidenceDTO `json:"evidence"`
}

// MatchResultDTO matches POST /api/v1/matches in docs/frontend/api.md.
type MatchResultDTO struct {
	Items        []MatchItemDTO `json:"items"`
	Mode         string         `json:"mode"`
	SnapshotDate string         `json:"snapshotDate"`
}

// MatchService performs baseline keyword/evidence matching against the active
// MySQL snapshot (used before AI deployment and as graceful fallback).
type MatchService struct {
	snapshots *SnapshotService
	rankings  RankingStore
	faculty   FacultyStore
}

func NewMatchService(snapshots *SnapshotService, rankings RankingStore, faculty FacultyStore) *MatchService {
	return &MatchService{
		snapshots: snapshots,
		rankings:  rankings,
		faculty:   faculty,
	}
}

// MatchProfile matches user-supplied direction and summary against snapshot
// research evidence and returns up to 30 ranked candidates.
func (s *MatchService) MatchProfile(ctx context.Context, input MatchInput) (MatchResultDTO, error) {
	direction := strings.TrimSpace(input.Direction)
	summary := strings.TrimSpace(input.Summary)
	if direction == "" && summary == "" {
		return MatchResultDTO{}, ErrEmptyProfile
	}

	snap, err := s.snapshots.ResolveSnapshot(ctx, "")
	if err != nil {
		return MatchResultDTO{}, err
	}

	rows, evByFaculty, err := s.rankings.ListFacultyForRanking(
		ctx,
		snap.SnapshotDate,
		snap.PublicationYearFrom,
		snap.PublicationYearTo,
	)
	if err != nil {
		return MatchResultDTO{}, err
	}

	combinedInput := strings.ToLower(direction + " " + summary)
	inputTerms := extractDistinctTerms(combinedInput)

	type scoredCandidate struct {
		row      model.Faculty
		school   string
		evidence []model.FacultyResearchEvidence
		matches  []string
	}

	scored := make([]scoredCandidate, 0)
	for _, row := range rows {
		ev := evByFaculty[row.FacultyID]
		searchable := strings.ToLower(buildSearchableEvidence(ev))
		tags := buildMatchTags(ev, searchable)

		matched := make([]string, 0)
		seen := make(map[string]struct{})
		addMatch := func(term string) {
			key := strings.ToLower(term)
			if key == "" {
				return
			}
			if _, ok := seen[key]; !ok {
				seen[key] = struct{}{}
				matched = append(matched, term)
			}
		}

		for _, tag := range tags {
			if strings.Contains(combinedInput, strings.ToLower(tag)) {
				addMatch(tag)
			}
		}

		evidenceWords := extractTermSet(searchable)
		for _, term := range inputTerms {
			if _, ok := evidenceWords[term]; ok {
				addMatch(term)
			}
		}

		if len(matched) == 0 {
			continue
		}
		scored = append(scored, scoredCandidate{
			row:      row.Faculty,
			school:   row.SchoolNameEN,
			evidence: ev,
			matches:  matched,
		})
	}

	sort.Slice(scored, func(i, j int) bool {
		if len(scored[i].matches) != len(scored[j].matches) {
			return len(scored[i].matches) > len(scored[j].matches)
		}
		if cmp := strings.Compare(scored[i].row.Name, scored[j].row.Name); cmp != 0 {
			return cmp < 0
		}
		return scored[i].row.FacultyID < scored[j].row.FacultyID
	})

	if len(scored) > maxMatchResults {
		scored = scored[:maxMatchResults]
	}

	ids := make([]string, 0, len(scored))
	for _, c := range scored {
		ids = append(ids, c.row.FacultyID)
	}
	hydration, err := s.faculty.HydrateFaculty(ctx, snap.SnapshotDate, ids)
	if err != nil {
		return MatchResultDTO{}, err
	}

	items := make([]MatchItemDTO, 0, len(scored))
	for _, c := range scored {
		dto := model.BuildAdvisorDTO(
			c.row,
			c.school,
			c.evidence,
			hydration.AdmissionsByFaculty[c.row.FacultyID],
			hydration.PublicationsByFaculty[c.row.FacultyID],
		)

		level := "limited"
		if len(c.matches) >= 2 {
			level = "related"
		}

		topTerms := c.matches
		if len(topTerms) > 3 {
			topTerms = topTerms[:3]
		}
		reason := "研究资料中匹配到的术语：" + strings.Join(topTerms, "、") + "。"

		evidencePapers := make([]MatchEvidenceDTO, 0, 2)
		for _, paper := range dto.Papers {
			lowerTitle := strings.ToLower(paper.Title)
			if titleMatchesAny(lowerTitle, c.matches) {
				evidencePapers = append(evidencePapers, MatchEvidenceDTO{
					Title: paper.Title,
					Year:  paper.Year,
				})
				if len(evidencePapers) == 2 {
					break
				}
			}
		}

		items = append(items, MatchItemDTO{
			Advisor:  dto,
			Level:    level,
			Reason:   reason,
			Evidence: evidencePapers,
		})
	}

	return MatchResultDTO{
		Items:        items,
		Mode:         MatchModeSnapshotKeywords,
		SnapshotDate: model.FormatDate(snap.SnapshotDate),
	}, nil
}

func buildMatchTags(ev []model.FacultyResearchEvidence, lowerSearchable string) []string {
	seen := make(map[string]struct{})
	tags := make([]string, 0, 32)
	add := func(label string) {
		cleaned := model.CleanText(label, 128)
		if cleaned == "" {
			return
		}
		key := strings.ToLower(cleaned)
		if _, exists := seen[key]; !exists {
			seen[key] = struct{}{}
			tags = append(tags, cleaned)
		}
	}

	for _, e := range ev {
		switch e.EvidenceKind {
		case model.EvidenceKindOfficialTopic, model.EvidenceKindPaperTopic, model.EvidenceKindCSRankingsArea:
			if len(tags) < 30 {
				add(e.EvidenceText)
			}
		}
	}
	for _, group := range model.ClassifyAcademicFields(lowerSearchable) {
		add(group)
	}
	return tags
}

func extractDistinctTerms(lowerText string) []string {
	raw := englishWordPattern.FindAllString(lowerText, -1)
	seen := make(map[string]struct{}, len(raw))
	out := make([]string, 0, len(raw))
	for _, w := range raw {
		if _, stop := matchStopWords[w]; stop {
			continue
		}
		if _, ok := seen[w]; !ok {
			seen[w] = struct{}{}
			out = append(out, w)
		}
	}
	return out
}

func extractTermSet(lowerText string) map[string]struct{} {
	raw := englishWordPattern.FindAllString(lowerText, -1)
	set := make(map[string]struct{}, len(raw))
	for _, w := range raw {
		set[w] = struct{}{}
	}
	return set
}

func titleMatchesAny(lowerTitle string, matches []string) bool {
	for _, m := range matches {
		lowerM := strings.ToLower(m)
		if lowerM != "" && strings.Contains(lowerTitle, lowerM) {
			return true
		}
		// Also check English aliases when the matched tag is a Chinese field label.
		if aliases, ok := model.AcademicFieldAliases[m]; ok {
			for _, alias := range aliases {
				if strings.Contains(lowerTitle, strings.ToLower(alias)) {
					return true
				}
			}
		}
	}
	return false
}
