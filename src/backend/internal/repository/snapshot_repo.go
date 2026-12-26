package repository

import (
	"context"
	"errors"
	"fmt"
	"time"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

// ErrNotFound is returned by repositories when a requested record does not exist.
var ErrNotFound = errors.New("record not found")

// SnapshotRepository provides read access to `faculty_snapshots`.
type SnapshotRepository struct {
	db *gorm.DB
}

func NewSnapshotRepository(db *gorm.DB) *SnapshotRepository {
	return &SnapshotRepository{db: db}
}

func (r *SnapshotRepository) ListSnapshots(ctx context.Context) ([]model.FacultySnapshot, error) {
	var snapshots []model.FacultySnapshot
	if err := r.db.WithContext(ctx).
		Order("snapshot_date DESC").
		Find(&snapshots).Error; err != nil {
		return nil, fmt.Errorf("list snapshots: %w", err)
	}
	return snapshots, nil
}

func (r *SnapshotRepository) GetLatestSnapshot(ctx context.Context) (*model.FacultySnapshot, error) {
	var snap model.FacultySnapshot
	err := r.db.WithContext(ctx).
		Order("snapshot_date DESC").
		Limit(1).
		Take(&snap).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("get latest snapshot: %w", err)
	}
	return &snap, nil
}

func (r *SnapshotRepository) GetSnapshotByDate(ctx context.Context, date time.Time) (*model.FacultySnapshot, error) {
	var snap model.FacultySnapshot
	err := r.db.WithContext(ctx).
		Where("snapshot_date = ?", date.Format("2006-01-02")).
		Take(&snap).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("get snapshot by date: %w", err)
	}
	return &snap, nil
}
