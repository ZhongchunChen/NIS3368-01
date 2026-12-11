package service

import (
	"context"
	"encoding/json"
	"sort"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

var validRankSorts = map[string]struct{}{
	"rank":          {},
	"name":          {},
	"school":        {},
	"academicField": {},
	"publications":  {},
	"citations":     {},
	"rankScore":     {},
}

// RankingStore is the storage contract needed by RankingService.
type RankingStore interface {
	ListFacultyForRanking(ctx context.Context, snapshotDate time.Time, periodFrom, periodTo uint16) ([]repository.FacultyRankingRow, map[string][]model.FacultyResearchEvidence, error)
}

// RankingInput holds validated query criteria for GET /api/v1/rankings.
type RankingInput struct {
	SnapshotDate string
	Field        string
	Region       string
	Period       string // "all" or "recent"
	Sort         string // rank|name|school|academicField|publications|citations|rankScore
	Order        string // asc|desc
	Page         int
	PageSize     int
}

// RankedAdvisorDTO embeds AdvisorDTO and adds rank and rankScore matching
// docs/frontend/api.md. Both rank and rankScore preserve JSON null explicitly.
type RankedAdvisorDTO struct {
	model.AdvisorDTO
	Rank      *int     `json:"rank"`
	RankScore *float64 `json:"rankScore"`
}

// RankingsDTO matches GET /api/v1/rankings in docs/frontend/api.md.
type RankingsDTO struct {
	Items        []RankedAdvisorDTO `json:"items"`
	Total        int64              `json:"total"`
	Page         int                `json:"page"`
	PageSize     int                `json:"pageSize"`
	Period       string             `json:"period"`
	Dataset      string             `json:"dataset"`
	SnapshotDate string             `json:"snapshotDate"`
}

// RankingService computes snapshot-bound DBLP rankings matching frontend/server.cjs.
type RankingService struct {
	snapshots *SnapshotService
	rankings  RankingStore
	faculty   FacultyStore
	cache     repository.QueryCache
	cacheTTL  time.Duration
}

func NewRankingService(snapshots *SnapshotService, rankings RankingStore, faculty FacultyStore) *RankingService {
	return &RankingService{
		snapshots: snapshots,
		rankings:  rankings,
		faculty:   faculty,
	}
}

// WithCache attaches an optional snapshot-aware Redis query cache.
func (s *RankingService) WithCache(cache repository.QueryCache, ttl time.Duration) *RankingService {
	s.cache = cache
	s.cacheTTL = ttl
	return s
}

// GetRankings resolves the snapshot, computes DBLP period rankings with NULLs
// strictly preserved and sorted last, and hydrates page items.
func (s *RankingService) GetRankings(ctx context.Context, input RankingInput) (RankingsDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, input.SnapshotDate)
	if err != nil {
		return RankingsDTO{}, err
	}

	field := input.Field
	if field == "" {
		field = model.AcademicFieldAll
	}
	if !isAllowedAcademicField(field) {
		return RankingsDTO{}, ErrInvalidParameter
	}

	if input.Region != "" && input.Region != model.DefaultSnapshotRegion {
		return RankingsDTO{}, ErrInvalidParameter
	}

	period := input.Period
	if period == "" {
		period = "all"
	}
	if period != "all" && period != "recent" {
		return RankingsDTO{}, ErrInvalidParameter
	}

	sortBy := input.Sort
	if sortBy == "" {
		sortBy = "rank"
	}
	if _, ok := validRankSorts[sortBy]; !ok {
		return RankingsDTO{}, ErrInvalidParameter
	}

	order := input.Order
	if order == "" {
		order = "asc"
	}
	if order != "asc" && order != "desc" {
		return RankingsDTO{}, ErrInvalidParameter
	}

	page := input.Page
	if page < 1 {
		page = 1
	}
	pageSize := input.PageSize
	if pageSize < 1 {
		pageSize = 30
	}

	periodFrom := snap.PublicationYearFrom
	periodTo := snap.PublicationYearTo
	if period == "recent" && snap.PublicationYearTo > snap.PublicationYearFrom {
		periodFrom = snap.PublicationYearTo - 1
	}

	snapDateStr := model.FormatDate(snap.SnapshotDate)
	cacheKey := repository.BuildSnapshotCacheKey("rankings", snapDateStr, map[string]any{
		"field":     field,
		"region":    input.Region,
		"period":    period,
		"sort":      sortBy,
		"order":     order,
		"page":      page,
		"page_size": pageSize,
	})
	if s.cache != nil {
		if raw, hit, err := s.cache.Get(ctx, cacheKey); err == nil && hit {
			var cached RankingsDTO
			if err := json.Unmarshal(raw, &cached); err == nil {
				return cached, nil
			}
		}
	}

	rows, evByFaculty, err := s.rankings.ListFacultyForRanking(ctx, snap.SnapshotDate, periodFrom, periodTo)
	if err != nil {
		return RankingsDTO{}, err
	}

	type candidate struct {
		row           repository.FacultyRankingRow
		evidence      []model.FacultyResearchEvidence
		name          string
		school        string
		academicField string
		publications  *int
		citations     *int
		rank          *int
	}

	candidates := make([]candidate, 0, len(rows))
	for _, row := range rows {
		ev := evByFaculty[row.FacultyID]
		if field != model.AcademicFieldAll {
			searchable := buildSearchableEvidence(ev)
			groups := model.ClassifyAcademicFields(searchable)
			if !containsString(groups, field) {
				continue
			}
		}

		// Known-count rule matches frontend/import_faculty.py:70.
		var pubCount *int
		if row.TotalSnapshotPubs > 0 || row.DBLPIndexedTotal != nil {
			v := row.PeriodPubs
			pubCount = &v
		}
		var citations *int
		if row.ScholarTotalCitations != nil {
			v := int(*row.ScholarTotalCitations)
			citations = &v
		}

		dtoPreview := model.BuildAdvisorDTO(row.Faculty, row.SchoolNameEN, ev, nil, nil)
		candidates = append(candidates, candidate{
			row:           row,
			evidence:      ev,
			name:          dtoPreview.Name,
			school:        dtoPreview.School,
			academicField: dtoPreview.AcademicField,
			publications:  pubCount,
			citations:     citations,
		})
	}

	// Step 1: Base snapshot rank order — publications DESC (NULLs last), tie-break name ASC, id ASC.
	sort.Slice(candidates, func(i, j int) bool {
		if cmp := compareIntPtr(candidates[i].publications, candidates[j].publications, -1); cmp != 0 {
			return cmp < 0
		}
		if cmp := strings.Compare(candidates[i].name, candidates[j].name); cmp != 0 {
			return cmp < 0
		}
		return candidates[i].row.FacultyID < candidates[j].row.FacultyID
	})

	for i := range candidates {
		if candidates[i].publications != nil {
			r := i + 1
			candidates[i].rank = &r
		}
	}

	// Step 2: Apply user-selected sort & order (NULLs always last, matching frontend/server.cjs:155).
	dir := 1
	if order == "desc" {
		dir = -1
	}
	sort.SliceStable(candidates, func(i, j int) bool {
		a, b := candidates[i], candidates[j]
		var cmp int
		switch sortBy {
		case "rank":
			cmp = compareIntPtr(a.rank, b.rank, dir)
		case "name":
			cmp = strings.Compare(a.name, b.name) * dir
		case "school":
			cmp = strings.Compare(a.school, b.school) * dir
		case "academicField":
			cmp = strings.Compare(a.academicField, b.academicField) * dir
		case "publications":
			cmp = compareIntPtr(a.publications, b.publications, dir)
		case "citations":
			cmp = compareIntPtr(a.citations, b.citations, dir)
		case "rankScore":
			// Snapshot rankings have rankScore == null for all rows; preserve base rank order.
			cmp = 0
		}
		return cmp < 0
	})

	total := int64(len(candidates))
	start := (page - 1) * pageSize
	if start >= len(candidates) {
		return RankingsDTO{
			Items:        []RankedAdvisorDTO{},
			Total:        total,
			Page:         page,
			PageSize:     pageSize,
			Period:       period,
			Dataset:      DatasetModeSnapshot,
			SnapshotDate: model.FormatDate(snap.SnapshotDate),
		}, nil
	}
	end := start + pageSize
	if end > len(candidates) {
		end = len(candidates)
	}
	pageSlice := candidates[start:end]

	// Hydrate papers & admissions only for the current page.
	pageIDs := make([]string, 0, len(pageSlice))
	for _, c := range pageSlice {
		pageIDs = append(pageIDs, c.row.FacultyID)
	}
	hydration, err := s.faculty.HydrateFaculty(ctx, snap.SnapshotDate, pageIDs)
	if err != nil {
		return RankingsDTO{}, err
	}

	items := make([]RankedAdvisorDTO, 0, len(pageSlice))
	for _, c := range pageSlice {
		dto := model.BuildAdvisorDTO(
			c.row.Faculty,
			c.row.SchoolNameEN,
			c.evidence,
			hydration.AdmissionsByFaculty[c.row.FacultyID],
			hydration.PublicationsByFaculty[c.row.FacultyID],
		)
		// Reflect the selected ranking period ("all" vs "recent") in publications.
		dto.Publications = c.publications

		items = append(items, RankedAdvisorDTO{
			AdvisorDTO: dto,
			Rank:       c.rank,
			RankScore:  nil,
		})
	}

	res := RankingsDTO{
		Items:        items,
		Total:        total,
		Page:         page,
		PageSize:     pageSize,
		Period:       period,
		Dataset:      DatasetModeSnapshot,
		SnapshotDate: snapDateStr,
	}
	if s.cache != nil && s.cacheTTL > 0 {
		if raw, err := json.Marshal(res); err == nil {
			_ = s.cache.Set(ctx, cacheKey, raw, s.cacheTTL)
		}
	}
	return res, nil
}

func isAllowedAcademicField(field string) bool {
	if field == model.AcademicFieldAll {
		return true
	}
	for _, f := range model.AcademicFieldOrder {
		if f == field {
			return true
		}
	}
	return false
}

func buildSearchableEvidence(ev []model.FacultyResearchEvidence) string {
	if len(ev) == 0 {
		return ""
	}
	parts := make([]string, 0, len(ev))
	for _, e := range ev {
		if t := model.CleanText(e.EvidenceText, 2000); t != "" {
			parts = append(parts, t)
		}
	}
	return strings.Join(parts, " ")
}

func containsString(items []string, target string) bool {
	for _, item := range items {
		if item == target {
			return true
		}
	}
	return false
}

// compareIntPtr compares two nullable ints, placing nil ALWAYS last regardless of direction.
func compareIntPtr(a, b *int, dir int) int {
	if a == nil && b == nil {
		return 0
	}
	if a == nil {
		return 1
	}
	if b == nil {
		return -1
	}
	if *a < *b {
		return -1 * dir
	}
	if *a > *b {
		return 1 * dir
	}
	return 0
}
