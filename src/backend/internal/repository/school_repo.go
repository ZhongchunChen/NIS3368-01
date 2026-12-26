package repository

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

// SchoolFilter defines validated query criteria for listing schools in a snapshot.
type SchoolFilter struct {
	SnapshotDate time.Time
	SchoolKey    string
	Query        string
	Sort         string // "rank" (default) or "name"
	Page         int
	PageSize     int
}

// SchoolRepository provides read access to `schools`.
type SchoolRepository struct {
	db *gorm.DB
}

func NewSchoolRepository(db *gorm.DB) *SchoolRepository {
	return &SchoolRepository{db: db}
}

func (r *SchoolRepository) ListSchools(ctx context.Context, filter SchoolFilter) ([]model.School, int64, error) {
	dateStr := filter.SnapshotDate.Format("2006-01-02")
	q := r.db.WithContext(ctx).Model(&model.School{}).Where("snapshot_date = ?", dateStr)

	if filter.SchoolKey != "" {
		q = q.Where("school_key = ?", filter.SchoolKey)
	}
	if filter.Query != "" {
		pattern := "%" + escapeLike(filter.Query) + "%"
		q = q.Where(
			"(name_en LIKE ? ESCAPE '\\\\' OR name_zh LIKE ? ESCAPE '\\\\' OR short_name LIKE ? ESCAPE '\\\\')",
			pattern, pattern, pattern,
		)
	}

	var total int64
	if err := q.Count(&total).Error; err != nil {
		return nil, 0, fmt.Errorf("count schools: %w", err)
	}

	orderBy := "us_news_rank ASC, source_rank_row ASC, school_key ASC"
	if filter.Sort == "name" {
		orderBy = "name_en ASC, school_key ASC"
	}

	page := filter.Page
	if page < 1 {
		page = 1
	}
	pageSize := filter.PageSize
	if pageSize < 1 {
		pageSize = 30
	}
	offset := (page - 1) * pageSize

	var schools []model.School
	if err := q.Order(orderBy).Offset(offset).Limit(pageSize).Find(&schools).Error; err != nil {
		return nil, 0, fmt.Errorf("list schools: %w", err)
	}
	return schools, total, nil
}

func (r *SchoolRepository) ListAllSchoolNames(ctx context.Context, snapshotDate time.Time) ([]string, error) {
	var names []string
	if err := r.db.WithContext(ctx).
		Model(&model.School{}).
		Where("snapshot_date = ?", snapshotDate.Format("2006-01-02")).
		Order("name_en ASC").
		Pluck("DISTINCT name_en", &names).Error; err != nil {
		return nil, fmt.Errorf("list school names: %w", err)
	}
	if names == nil {
		names = []string{}
	}
	return names, nil
}

func (r *SchoolRepository) GetSchoolByKey(ctx context.Context, snapshotDate time.Time, schoolKey string) (*model.School, error) {
	var school model.School
	err := r.db.WithContext(ctx).
		Where("snapshot_date = ? AND school_key = ?", snapshotDate.Format("2006-01-02"), schoolKey).
		Take(&school).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("get school by key: %w", err)
	}
	return &school, nil
}

func escapeLike(input string) string {
	replacer := strings.NewReplacer(`\`, `\\`, `%`, `\%`, `_`, `\_`)
	return replacer.Replace(input)
}
