package service

import (
	"context"
	"errors"
	"regexp"
	"sort"
	"strings"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

const (
	MatchModeSnapshotKeywords = "snapshot-keywords"
	MatchModeAISemantic       = "ai-semantic"
	maxMatchResults           = 30
	defaultAITopK             = 5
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
	RequestID string
	SkipAI    bool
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

// MatchService performs AI semantic matching (when configured and available)
// with transparent fallback to baseline keyword/evidence matching against the
// active MySQL snapshot.
type MatchService struct {
	snapshots *SnapshotService
	rankings  RankingStore
	faculty   FacultyStore
	ai        AIClient
	log       *zap.Logger
}

func NewMatchService(snapshots *SnapshotService, rankings RankingStore, faculty FacultyStore) *MatchService {
	return &MatchService{
		snapshots: snapshots,
		rankings:  rankings,
		faculty:   faculty,
	}
}

// WithAIClient attaches the optional internal AI client for semantic matching.
func (s *MatchService) WithAIClient(ai AIClient, log *zap.Logger) *MatchService {
	s.ai = ai
	s.log = log
	return s
}

// HasAI reports whether an internal AI client is configured on this service.
func (s *MatchService) HasAI() bool {
	return s.ai != nil
}

// MatchProfile matches user-supplied direction and summary against the active
// snapshot, using AI semantic matching when available and falling back cleanly
// to snapshot keyword matching when AI is unavailable.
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

	if s.ai != nil && !input.SkipAI {
		if aiResult, ok := s.tryAIMatch(ctx, snap, direction, summary, input.RequestID); ok {
			return aiResult, nil
		}
	}

	return s.matchProfileFallback(ctx, snap, direction, summary)
}

func (s *MatchService) tryAIMatch(
	ctx context.Context,
	snap *model.FacultySnapshot,
	direction, summary, requestID string,
) (MatchResultDTO, bool) {
	snapDateStr := model.FormatDate(snap.SnapshotDate)
	aiRes, err := s.ai.Match(ctx, AIMatchRequest{
		SnapshotDate: snapDateStr,
		Direction:    direction,
		Summary:      summary,
		TopK:         defaultAITopK,
		RequestID:    requestID,
	})
	if err != nil {
		if s.log != nil {
			s.log.Warn("ai semantic match unavailable, falling back to snapshot keywords",
				zap.String("request_id", requestID),
				zap.String("snapshot_date", snapDateStr),
				zap.Error(err),
			)
		}
		return MatchResultDTO{}, false
	}

	if len(aiRes.Items) == 0 {
		return MatchResultDTO{}, false
	}

	ids := make([]string, 0, len(aiRes.Items))
	seen := make(map[string]struct{}, len(aiRes.Items))
	for _, item := range aiRes.Items {
		id := strings.TrimSpace(item.AdvisorID)
		if id == "" {
			continue
		}
		if _, exists := seen[id]; !exists {
			seen[id] = struct{}{}
			ids = append(ids, id)
		}
	}
	if len(ids) == 0 {
		return MatchResultDTO{}, false
	}

	rows, _, err := s.faculty.ListFaculty(ctx, repository.FacultyFilter{
		SnapshotDate: snap.SnapshotDate,
		IDs:          ids,
		Page:         1,
		PageSize:     len(ids),
	})
	if err != nil {
		if s.log != nil {
			s.log.Warn("failed to load faculty rows for ai match hydration, falling back",
				zap.String("request_id", requestID),
				zap.Error(err),
			)
		}
		return MatchResultDTO{}, false
	}
	if len(rows) == 0 {
		return MatchResultDTO{}, false
	}

	rowByID := make(map[string]repository.FacultyWithSchool, len(rows))
	validIDs := make([]string, 0, len(rows))
	for _, r := range rows {
		rowByID[r.FacultyID] = r
		validIDs = append(validIDs, r.FacultyID)
	}

	hydration, err := s.faculty.HydrateFaculty(ctx, snap.SnapshotDate, validIDs)
	if err != nil {
		if s.log != nil {
			s.log.Warn("failed to hydrate faculty details for ai match, falling back",
				zap.String("request_id", requestID),
				zap.Error(err),
			)
		}
		return MatchResultDTO{}, false
	}

	items := make([]MatchItemDTO, 0, len(aiRes.Items))
	emitted := make(map[string]struct{}, len(aiRes.Items))
	for _, candidate := range aiRes.Items {
		id := strings.TrimSpace(candidate.AdvisorID)
		if _, dup := emitted[id]; dup {
			continue
		}
		row, ok := rowByID[id]
		if !ok {
			continue
		}
		reason := strings.TrimSpace(candidate.Reason)
		if reason == "" {
			continue
		}

		level := "limited"
		if candidate.Level == "related" {
			level = "related"
		}

		evidence := make([]MatchEvidenceDTO, 0, len(candidate.Evidence))
		for _, ev := range candidate.Evidence {
			title := strings.TrimSpace(ev.Title)
			if title == "" {
				continue
			}
			evidence = append(evidence, MatchEvidenceDTO{
				Title: title,
				Year:  ev.Year,
			})
		}

		dto := model.BuildAdvisorDTO(
			row.Faculty,
			row.SchoolNameEN,
			hydration.EvidenceByFaculty[row.FacultyID],
			hydration.AdmissionsByFaculty[row.FacultyID],
			hydration.PublicationsByFaculty[row.FacultyID],
		)

		emitted[id] = struct{}{}
		items = append(items, MatchItemDTO{
			Advisor:  dto,
			Level:    level,
			Reason:   reason,
			Evidence: evidence,
		})
	}
	if len(items) == 0 {
		return MatchResultDTO{}, false
	}

	return MatchResultDTO{
		Items:        items,
		Mode:         MatchModeAISemantic,
		SnapshotDate: snapDateStr,
	}, true
}

func (s *MatchService) matchProfileFallback(
	ctx context.Context,
	snap *model.FacultySnapshot,
	direction, summary string,
) (MatchResultDTO, error) {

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
