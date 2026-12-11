package service

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

const DatasetModeSnapshot = "faculty-snapshot"

// SchoolStore is the storage contract needed by SchoolService.
type SchoolStore interface {
	ListSchools(ctx context.Context, filter repository.SchoolFilter) ([]model.School, int64, error)
	ListAllSchoolNames(ctx context.Context, snapshotDate time.Time) ([]string, error)
	GetSchoolByKey(ctx context.Context, snapshotDate time.Time, schoolKey string) (*model.School, error)
}

// PeriodDTO matches docs/frontend/api.md (`periods: {id, label}[]`).
type PeriodDTO struct {
	ID    string `json:"id"`
	Label string `json:"label"`
}

// FiltersDTO matches GET /api/v1/filters in docs/frontend/api.md and frontend/server.cjs.
type FiltersDTO struct {
	Schools      []string    `json:"schools"`
	Colleges     []string    `json:"colleges"`
	Majors       []string    `json:"majors"`
	Fields       []string    `json:"fields"`
	Regions      []string    `json:"regions"`
	Periods      []PeriodDTO `json:"periods"`
	Dataset      string      `json:"dataset"`
	SnapshotDate string      `json:"snapshotDate"`
}

// SchoolSummaryDTO represents a school item in GET /api/v1/schools.
type SchoolSummaryDTO struct {
	SnapshotDate  string  `json:"snapshotDate"`
	SchoolKey     string  `json:"schoolKey"`
	NameEN        string  `json:"nameEn"`
	NameZH        string  `json:"nameZh"`
	ShortName     string  `json:"shortName"`
	USNewsRank    int     `json:"usNewsRank"`
	SourceRankRow int     `json:"sourceRankRow"`
	RankSourceURL *string `json:"rankSourceUrl"`
	ArchiveName   string  `json:"archiveName"`
}

// SchoolDetailDTO represents a single school with full JSON metadata in GET /api/v1/schools/:school_key.
type SchoolDetailDTO struct {
	SchoolSummaryDTO
	PublicationYearFrom int           `json:"publicationYearFrom"`
	PublicationYearTo   int           `json:"publicationYearTo"`
	Coverage            model.JSONRaw `json:"coverage"`
	Programs            model.JSONRaw `json:"programs"`
	Sources             model.JSONRaw `json:"sources"`
	CSRankingsCoverage  model.JSONRaw `json:"csrankingsCoverage"`
}

// SchoolListDTO represents paginated school results bound to a resolved snapshot.
type SchoolListDTO struct {
	SnapshotDate        string             `json:"snapshotDate"`
	PublicationYearFrom int                `json:"publicationYearFrom"`
	PublicationYearTo   int                `json:"publicationYearTo"`
	Items               []SchoolSummaryDTO `json:"items"`
	Total               int64              `json:"total"`
	Page                int                `json:"page"`
	PageSize            int                `json:"pageSize"`
}

// SchoolListInput carries validated request parameters for listing schools.
type SchoolListInput struct {
	SnapshotDate string
	SchoolKey    string
	Query        string
	Sort         string
	Page         int
	PageSize     int
}

// SchoolService serves filter dictionaries and snapshot-bound school queries.
type SchoolService struct {
	snapshots *SnapshotService
	schools   SchoolStore
	cache     repository.QueryCache
	cacheTTL  time.Duration
}

func NewSchoolService(snapshots *SnapshotService, schools SchoolStore) *SchoolService {
	return &SchoolService{
		snapshots: snapshots,
		schools:   schools,
	}
}

// WithCache attaches an optional snapshot-aware Redis query cache.
func (s *SchoolService) WithCache(cache repository.QueryCache, ttl time.Duration) *SchoolService {
	s.cache = cache
	s.cacheTTL = ttl
	return s
}

// GetFilters builds the frontend filter dictionary for the resolved snapshot.
func (s *SchoolService) GetFilters(ctx context.Context, rawSnapshotDate string) (FiltersDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, rawSnapshotDate)
	if err != nil {
		return FiltersDTO{}, err
	}

	snapDateStr := model.FormatDate(snap.SnapshotDate)
	cacheKey := repository.BuildSnapshotCacheKey("filters", snapDateStr, nil)
	if s.cache != nil {
		if raw, hit, err := s.cache.Get(ctx, cacheKey); err == nil && hit {
			var cached FiltersDTO
			if err := json.Unmarshal(raw, &cached); err == nil {
				return cached, nil
			}
		}
	}

	rawNames, err := s.schools.ListAllSchoolNames(ctx, snap.SnapshotDate)
	if err != nil {
		return FiltersDTO{}, err
	}
	schoolNames := make([]string, 0, len(rawNames))
	seen := make(map[string]struct{}, len(rawNames))
	for _, n := range rawNames {
		cleaned := model.CleanText(n, 255)
		if cleaned == "" {
			continue
		}
		if _, ok := seen[cleaned]; !ok {
			seen[cleaned] = struct{}{}
			schoolNames = append(schoolNames, cleaned)
		}
	}
	sort.Strings(schoolNames)

	fields := make([]string, 0, 1+len(model.AcademicFieldOrder))
	fields = append(fields, model.AcademicFieldAll)
	fields = append(fields, model.AcademicFieldOrder...)

	firstYear := int(snap.PublicationYearFrom)
	lastYear := int(snap.PublicationYearTo)
	recentFrom := lastYear - 1
	if recentFrom < firstYear {
		recentFrom = firstYear
	}

	dto := FiltersDTO{
		Schools:  schoolNames,
		Colleges: []string{},
		Majors:   []string{model.DefaultSnapshotMajor},
		Fields:   fields,
		Regions:  []string{model.DefaultSnapshotRegion},
		Periods: []PeriodDTO{
			{ID: "all", Label: fmt.Sprintf("%d–%d", firstYear, lastYear)},
			{ID: "recent", Label: fmt.Sprintf("%d–%d", recentFrom, lastYear)},
		},
		Dataset:      DatasetModeSnapshot,
		SnapshotDate: snapDateStr,
	}
	if s.cache != nil && s.cacheTTL > 0 {
		if raw, err := json.Marshal(dto); err == nil {
			_ = s.cache.Set(ctx, cacheKey, raw, s.cacheTTL)
		}
	}
	return dto, nil
}

// ListSchools queries schools bound to the resolved snapshot.
func (s *SchoolService) ListSchools(ctx context.Context, input SchoolListInput) (SchoolListDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, input.SnapshotDate)
	if err != nil {
		return SchoolListDTO{}, err
	}

	sortBy := input.Sort
	if sortBy == "" {
		sortBy = "rank"
	}
	if sortBy != "rank" && sortBy != "name" {
		return SchoolListDTO{}, ErrInvalidParameter
	}

	page := input.Page
	if page < 1 {
		page = 1
	}
	pageSize := input.PageSize
	if pageSize < 1 {
		pageSize = 30
	}

	rows, total, err := s.schools.ListSchools(ctx, repository.SchoolFilter{
		SnapshotDate: snap.SnapshotDate,
		SchoolKey:    input.SchoolKey,
		Query:        input.Query,
		Sort:         sortBy,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		return SchoolListDTO{}, err
	}

	snapDateStr := model.FormatDate(snap.SnapshotDate)
	items := make([]SchoolSummaryDTO, 0, len(rows))
	for _, row := range rows {
		items = append(items, toSchoolSummaryDTO(row, snapDateStr))
	}

	return SchoolListDTO{
		SnapshotDate:        snapDateStr,
		PublicationYearFrom: int(snap.PublicationYearFrom),
		PublicationYearTo:   int(snap.PublicationYearTo),
		Items:               items,
		Total:               total,
		Page:                page,
		PageSize:            pageSize,
	}, nil
}

// GetSchoolByKey returns a single school with full JSON metadata for the resolved snapshot.
func (s *SchoolService) GetSchoolByKey(ctx context.Context, rawSnapshotDate, schoolKey string) (SchoolDetailDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, rawSnapshotDate)
	if err != nil {
		return SchoolDetailDTO{}, err
	}

	row, err := s.schools.GetSchoolByKey(ctx, snap.SnapshotDate, schoolKey)
	if errors.Is(err, repository.ErrNotFound) {
		return SchoolDetailDTO{}, ErrSchoolNotFound
	}
	if err != nil {
		return SchoolDetailDTO{}, err
	}

	snapDateStr := model.FormatDate(snap.SnapshotDate)
	return SchoolDetailDTO{
		SchoolSummaryDTO:    toSchoolSummaryDTO(*row, snapDateStr),
		PublicationYearFrom: int(snap.PublicationYearFrom),
		PublicationYearTo:   int(snap.PublicationYearTo),
		Coverage:            row.Coverage,
		Programs:            row.Programs,
		Sources:             row.Sources,
		CSRankingsCoverage:  row.CSRankingsCoverage,
	}, nil
}

func toSchoolSummaryDTO(row model.School, snapDateStr string) SchoolSummaryDTO {
	rankURL := row.RankSourceURL
	return SchoolSummaryDTO{
		SnapshotDate:  snapDateStr,
		SchoolKey:     row.SchoolKey,
		NameEN:        model.CleanText(row.NameEN, 255),
		NameZH:        model.CleanText(row.NameZH, 255),
		ShortName:     model.CleanText(row.ShortName, 80),
		USNewsRank:    int(row.USNewsRank),
		SourceRankRow: int(row.SourceRankRow),
		RankSourceURL: model.SanitizeHTTPSURL(&rankURL),
		ArchiveName:   row.ArchiveName,
	}
}
