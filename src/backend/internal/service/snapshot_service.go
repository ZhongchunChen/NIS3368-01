package service

import (
	"context"
	"errors"
	"regexp"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

var (
	ErrInvalidSnapshotDate = errors.New("invalid snapshot_date format; expected YYYY-MM-DD")
	ErrSnapshotNotFound    = errors.New("snapshot not found")
	ErrSchoolNotFound      = errors.New("school not found")
	ErrInvalidParameter    = errors.New("invalid parameter")
)

var snapshotDatePattern = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)

// SnapshotStore is the storage contract needed by SnapshotService.
type SnapshotStore interface {
	ListSnapshots(ctx context.Context) ([]model.FacultySnapshot, error)
	GetLatestSnapshot(ctx context.Context) (*model.FacultySnapshot, error)
	GetSnapshotByDate(ctx context.Context, date time.Time) (*model.FacultySnapshot, error)
}

// SnapshotSummary is the public representation of an available data snapshot.
type SnapshotSummary struct {
	SnapshotDate        string `json:"snapshotDate"`
	PublicationYearFrom int    `json:"publicationYearFrom"`
	PublicationYearTo   int    `json:"publicationYearTo"`
}

// SnapshotListDTO is returned by GET /api/v1/snapshots.
type SnapshotListDTO struct {
	Items  []SnapshotSummary `json:"items"`
	Latest *string           `json:"latest"`
}

// SnapshotService resolves active snapshots and lists snapshot metadata.
type SnapshotService struct {
	store SnapshotStore
}

func NewSnapshotService(store SnapshotStore) *SnapshotService {
	return &SnapshotService{store: store}
}

// ResolveSnapshot returns the requested snapshot or the latest snapshot when
// rawDate is empty.
func (s *SnapshotService) ResolveSnapshot(ctx context.Context, rawDate string) (*model.FacultySnapshot, error) {
	trimmed := strings.TrimSpace(rawDate)
	if trimmed == "" {
		snap, err := s.store.GetLatestSnapshot(ctx)
		if errors.Is(err, repository.ErrNotFound) {
			return nil, ErrSnapshotNotFound
		}
		return snap, err
	}

	if !snapshotDatePattern.MatchString(trimmed) {
		return nil, ErrInvalidSnapshotDate
	}
	parsed, err := time.Parse("2006-01-02", trimmed)
	if err != nil {
		return nil, ErrInvalidSnapshotDate
	}

	snap, err := s.store.GetSnapshotByDate(ctx, parsed)
	if errors.Is(err, repository.ErrNotFound) {
		return nil, ErrSnapshotNotFound
	}
	return snap, err
}

// LatestSnapshotDate returns the newest snapshot date string (YYYY-MM-DD),
// implementing handler.SnapshotDateFunc for GET /api/v1/health.
func (s *SnapshotService) LatestSnapshotDate(ctx context.Context) (string, error) {
	snap, err := s.store.GetLatestSnapshot(ctx)
	if err != nil {
		return "", err
	}
	return model.FormatDate(snap.SnapshotDate), nil
}

// ListSnapshots returns all available snapshots ordered newest first.
func (s *SnapshotService) ListSnapshots(ctx context.Context) (SnapshotListDTO, error) {
	rows, err := s.store.ListSnapshots(ctx)
	if err != nil {
		return SnapshotListDTO{}, err
	}

	items := make([]SnapshotSummary, 0, len(rows))
	for _, row := range rows {
		items = append(items, SnapshotSummary{
			SnapshotDate:        model.FormatDate(row.SnapshotDate),
			PublicationYearFrom: int(row.PublicationYearFrom),
			PublicationYearTo:   int(row.PublicationYearTo),
		})
	}

	var latest *string
	if len(items) > 0 {
		v := items[0].SnapshotDate
		latest = &v
	}
	return SnapshotListDTO{
		Items:  items,
		Latest: latest,
	}, nil
}
