package service

import (
	"context"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

// PublicationStore is the storage contract needed by PublicationService.
type PublicationStore interface {
	ListPublications(ctx context.Context, filter repository.PublicationFilter) ([]model.Publication, int64, error)
	ListFacultyIDsByPublications(ctx context.Context, snapshotDate time.Time, dblpKeys []string) (map[string][]string, error)
	ListSchoolVenueStats(ctx context.Context, filter repository.VenueStatsFilter) ([]repository.SchoolVenueStatRow, int64, int64, error)
}

// PublicationListInput carries validated criteria for GET /api/v1/publications.
type PublicationListInput struct {
	SnapshotDate string
	Venue        string
	YearFrom     *uint16
	YearTo       *uint16
	SchoolKey    string
	FacultyID    string
	Query        string
	Page         int
	PageSize     int
}

// PublicationItemDTO is a deduplicated DBLP publication returned by GET /api/v1/publications.
type PublicationItemDTO struct {
	DBLPKey         string   `json:"dblpKey"`
	PublicationYear int      `json:"publicationYear"`
	Title           string   `json:"title"`
	Venue           string   `json:"venue"`
	URL             *string  `json:"url"`
	FacultyIDs      []string `json:"facultyIds"`
}

// PublicationListDTO is returned by GET /api/v1/publications.
type PublicationListDTO struct {
	SnapshotDate        string               `json:"snapshotDate"`
	PublicationYearFrom int                  `json:"publicationYearFrom"`
	PublicationYearTo   int                  `json:"publicationYearTo"`
	Items               []PublicationItemDTO `json:"items"`
	Total               int64                `json:"total"`
	Page                int                  `json:"page"`
	PageSize            int                  `json:"pageSize"`
}

// VenueStatsInput carries validated criteria for GET /api/v1/stats/venues.
type VenueStatsInput struct {
	SnapshotDate string
	Venue        string
	SchoolKey    string
	YearFrom     *uint16
	YearTo       *uint16
	Page         int
	PageSize     int
}

// SchoolVenueStatDTO represents deduplicated paper count for a (school, venue) pair.
type SchoolVenueStatDTO struct {
	SchoolKey  string `json:"schoolKey"`
	NameEN     string `json:"nameEn"`
	NameZH     string `json:"nameZh"`
	Venue      string `json:"venue"`
	PaperCount int64  `json:"paperCount"`
}

// VenueStatsDTO is returned by GET /api/v1/stats/venues.
type VenueStatsDTO struct {
	SnapshotDate       string               `json:"snapshotDate"`
	YearFrom           int                  `json:"yearFrom"`
	YearTo             int                  `json:"yearTo"`
	Venue              string               `json:"venue,omitempty"`
	DistinctPaperTotal int64                `json:"distinctPaperTotal"`
	Items              []SchoolVenueStatDTO `json:"items"`
	Total              int64                `json:"total"`
	Page               int                  `json:"page"`
	PageSize           int                  `json:"pageSize"`
}

// PublicationService provides deduplicated DBLP publication search and venue aggregations.
type PublicationService struct {
	snapshots    *SnapshotService
	publications PublicationStore
}

func NewPublicationService(snapshots *SnapshotService, publications PublicationStore) *PublicationService {
	return &PublicationService{
		snapshots:    snapshots,
		publications: publications,
	}
}

// ListPublications queries deduplicated publications bound to a single snapshot.
func (s *PublicationService) ListPublications(ctx context.Context, input PublicationListInput) (PublicationListDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, input.SnapshotDate)
	if err != nil {
		return PublicationListDTO{}, err
	}
	if input.YearFrom != nil && input.YearTo != nil && *input.YearFrom > *input.YearTo {
		return PublicationListDTO{}, ErrInvalidParameter
	}

	page := input.Page
	if page < 1 {
		page = 1
	}
	pageSize := input.PageSize
	if pageSize < 1 {
		pageSize = 30
	}

	rows, total, err := s.publications.ListPublications(ctx, repository.PublicationFilter{
		SnapshotDate: snap.SnapshotDate,
		Venue:        input.Venue,
		YearFrom:     input.YearFrom,
		YearTo:       input.YearTo,
		SchoolKey:    input.SchoolKey,
		FacultyID:    input.FacultyID,
		Query:        input.Query,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		return PublicationListDTO{}, err
	}

	keys := make([]string, 0, len(rows))
	for _, row := range rows {
		keys = append(keys, row.DBLPKey)
	}
	facultyByKey, err := s.publications.ListFacultyIDsByPublications(ctx, snap.SnapshotDate, keys)
	if err != nil {
		return PublicationListDTO{}, err
	}

	items := make([]PublicationItemDTO, 0, len(rows))
	for _, row := range rows {
		fIDs := facultyByKey[row.DBLPKey]
		if fIDs == nil {
			fIDs = []string{}
		}
		items = append(items, PublicationItemDTO{
			DBLPKey:         row.DBLPKey,
			PublicationYear: int(row.PublicationYear),
			Title:           model.CleanText(row.Title, 512),
			Venue:           model.CleanText(row.Venue, 255),
			URL:             model.SanitizeHTTPSURL(row.URL),
			FacultyIDs:      fIDs,
		})
	}

	return PublicationListDTO{
		SnapshotDate:        model.FormatDate(snap.SnapshotDate),
		PublicationYearFrom: int(snap.PublicationYearFrom),
		PublicationYearTo:   int(snap.PublicationYearTo),
		Items:               items,
		Total:               total,
		Page:                page,
		PageSize:            pageSize,
	}, nil
}

// GetVenueStats computes school-level COUNT(DISTINCT dblp_key) venue aggregations.
func (s *PublicationService) GetVenueStats(ctx context.Context, input VenueStatsInput) (VenueStatsDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, input.SnapshotDate)
	if err != nil {
		return VenueStatsDTO{}, err
	}

	yearFrom := snap.PublicationYearFrom
	if input.YearFrom != nil {
		yearFrom = *input.YearFrom
	}
	yearTo := snap.PublicationYearTo
	if input.YearTo != nil {
		yearTo = *input.YearTo
	}
	if yearFrom > yearTo {
		return VenueStatsDTO{}, ErrInvalidParameter
	}

	page := input.Page
	if page < 1 {
		page = 1
	}
	pageSize := input.PageSize
	if pageSize < 1 {
		pageSize = 30
	}

	rows, total, distinctTotal, err := s.publications.ListSchoolVenueStats(ctx, repository.VenueStatsFilter{
		SnapshotDate: snap.SnapshotDate,
		Venue:        input.Venue,
		SchoolKey:    input.SchoolKey,
		YearFrom:     yearFrom,
		YearTo:       yearTo,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		return VenueStatsDTO{}, err
	}

	items := make([]SchoolVenueStatDTO, 0, len(rows))
	for _, row := range rows {
		items = append(items, SchoolVenueStatDTO{
			SchoolKey:  row.SchoolKey,
			NameEN:     model.CleanText(row.NameEN, 255),
			NameZH:     model.CleanText(row.NameZH, 255),
			Venue:      model.CleanText(row.Venue, 255),
			PaperCount: row.PaperCount,
		})
	}

	return VenueStatsDTO{
		SnapshotDate:       model.FormatDate(snap.SnapshotDate),
		YearFrom:           int(yearFrom),
		YearTo:             int(yearTo),
		Venue:              input.Venue,
		DistinctPaperTotal: distinctTotal,
		Items:              items,
		Total:              total,
		Page:               page,
		PageSize:           pageSize,
	}, nil
}
