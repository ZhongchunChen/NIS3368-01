package repository

import (
	"context"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

// PublicationFilter defines validated, snapshot-scoped criteria for querying publications.
type PublicationFilter struct {
	SnapshotDate time.Time
	Venue        string
	YearFrom     *uint16
	YearTo       *uint16
	SchoolKey    string
	FacultyID    string
	Query        string
	Page         int
	PageSize     int
}

// VenueStatsFilter defines validated criteria for school-level venue counts.
type VenueStatsFilter struct {
	SnapshotDate time.Time
	Venue        string
	SchoolKey    string
	YearFrom     uint16
	YearTo       uint16
	Page         int
	PageSize     int
}

// SchoolVenueStatRow holds a single (school, venue) deduplicated paper count.
type SchoolVenueStatRow struct {
	SchoolKey  string `gorm:"column:school_key"`
	NameEN     string `gorm:"column:name_en"`
	NameZH     string `gorm:"column:name_zh"`
	Venue      string `gorm:"column:venue"`
	PaperCount int64  `gorm:"column:paper_count"`
}

// FacultyRankingRow holds base faculty metadata and deduplicated DBLP counts
// across both the full snapshot window and a requested period window.
type FacultyRankingRow struct {
	FacultyWithSchool
	TotalSnapshotPubs int `gorm:"column:total_snapshot_pubs"`
	PeriodPubs        int `gorm:"column:period_pubs"`
}

// PublicationRepository provides snapshot-bound read access to `publications`,
// `faculty_publications`, and ranking aggregates.
type PublicationRepository struct {
	db *gorm.DB
}

func NewPublicationRepository(db *gorm.DB) *PublicationRepository {
	return &PublicationRepository{db: db}
}

// ListPublications returns deduplicated publications in a snapshot.
// Co-authored papers matching school_key or faculty_id are filtered via EXISTS so
// each (snapshot_date, dblp_key) appears at most once.
func (r *PublicationRepository) ListPublications(ctx context.Context, filter PublicationFilter) ([]model.Publication, int64, error) {
	dateStr := filter.SnapshotDate.Format("2006-01-02")
	q := r.db.WithContext(ctx).Table("publications AS p").Where("p.snapshot_date = ?", dateStr)

	if filter.Venue != "" {
		q = q.Where("LOWER(p.venue) = ?", strings.ToLower(filter.Venue))
	}
	if filter.YearFrom != nil {
		q = q.Where("p.publication_year >= ?", *filter.YearFrom)
	}
	if filter.YearTo != nil {
		q = q.Where("p.publication_year <= ?", *filter.YearTo)
	}
	if filter.Query != "" {
		pattern := "%" + escapeLike(strings.ToLower(filter.Query)) + "%"
		q = q.Where("LOWER(p.title) LIKE ? ESCAPE '\\\\'", pattern)
	}
	if filter.FacultyID != "" {
		q = q.Where(
			"EXISTS (SELECT 1 FROM faculty_publications AS fp WHERE fp.snapshot_date = p.snapshot_date AND fp.dblp_key = p.dblp_key AND fp.faculty_id = ?)",
			filter.FacultyID,
		)
	}
	if filter.SchoolKey != "" {
		q = q.Where(
			"EXISTS (SELECT 1 FROM faculty_publications AS fp JOIN faculty AS f ON f.snapshot_date = fp.snapshot_date AND f.faculty_id = fp.faculty_id WHERE fp.snapshot_date = p.snapshot_date AND fp.dblp_key = p.dblp_key AND f.school_key = ?)",
			filter.SchoolKey,
		)
	}

	var total int64
	if err := q.Session(&gorm.Session{}).Count(&total).Error; err != nil {
		return nil, 0, fmt.Errorf("count publications: %w", err)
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

	var pubs []model.Publication
	if err := q.Session(&gorm.Session{}).
		Select("p.*").
		Order("p.publication_year DESC, p.venue ASC, p.dblp_key ASC").
		Offset(offset).
		Limit(pageSize).
		Scan(&pubs).Error; err != nil {
		return nil, 0, fmt.Errorf("list publications: %w", err)
	}
	return pubs, total, nil
}

// ListFacultyIDsByPublications returns linked faculty IDs per dblp_key in a single batched query.
func (r *PublicationRepository) ListFacultyIDsByPublications(ctx context.Context, snapshotDate time.Time, dblpKeys []string) (map[string][]string, error) {
	out := make(map[string][]string, len(dblpKeys))
	if len(dblpKeys) == 0 {
		return out, nil
	}

	type linkRow struct {
		DBLPKey   string `gorm:"column:dblp_key"`
		FacultyID string `gorm:"column:faculty_id"`
	}
	var rows []linkRow
	if err := r.db.WithContext(ctx).
		Table("faculty_publications").
		Select("dblp_key, faculty_id").
		Where("snapshot_date = ? AND dblp_key IN ?", snapshotDate.Format("2006-01-02"), dblpKeys).
		Order("dblp_key ASC, faculty_id ASC").
		Scan(&rows).Error; err != nil {
		return nil, fmt.Errorf("list faculty ids by publications: %w", err)
	}
	for _, row := range rows {
		out[row.DBLPKey] = append(out[row.DBLPKey], row.FacultyID)
	}
	return out, nil
}

// ListSchoolVenueStats computes school-level deduplicated paper counts using
// COUNT(DISTINCT p.dblp_key) alongside the globally deduplicated distinct paper total.
func (r *PublicationRepository) ListSchoolVenueStats(ctx context.Context, filter VenueStatsFilter) ([]SchoolVenueStatRow, int64, int64, error) {
	dateStr := filter.SnapshotDate.Format("2006-01-02")

	base := r.db.WithContext(ctx).
		Table("publications AS p").
		Joins("JOIN faculty_publications AS fp ON fp.snapshot_date = p.snapshot_date AND fp.dblp_key = p.dblp_key").
		Joins("JOIN faculty AS f ON f.snapshot_date = fp.snapshot_date AND f.faculty_id = fp.faculty_id").
		Joins("JOIN schools AS s ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key").
		Where("p.snapshot_date = ? AND p.publication_year BETWEEN ? AND ?", dateStr, filter.YearFrom, filter.YearTo)

	if filter.Venue != "" {
		base = base.Where("LOWER(p.venue) = ?", strings.ToLower(filter.Venue))
	}
	if filter.SchoolKey != "" {
		base = base.Where("s.school_key = ?", filter.SchoolKey)
	}

	// Globally deduplicated paper count across all matched schools (COUNT(DISTINCT p.dblp_key)).
	var distinctTotal int64
	if err := base.Session(&gorm.Session{}).
		Select("COUNT(DISTINCT p.dblp_key)").
		Scan(&distinctTotal).Error; err != nil {
		return nil, 0, 0, fmt.Errorf("count distinct venue papers: %w", err)
	}

	grouped := base.Session(&gorm.Session{}).
		Select("s.school_key, s.name_en, s.name_zh, p.venue, COUNT(DISTINCT p.dblp_key) AS paper_count").
		Group("s.school_key, s.name_en, s.name_zh, p.venue")

	var groupTotal int64
	if err := r.db.WithContext(ctx).
		Table("(?) AS grouped_stats", grouped).
		Count(&groupTotal).Error; err != nil {
		return nil, 0, 0, fmt.Errorf("count venue stat groups: %w", err)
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

	var rows []SchoolVenueStatRow
	if err := grouped.
		Order("paper_count DESC, s.school_key ASC, p.venue ASC").
		Offset(offset).
		Limit(pageSize).
		Scan(&rows).Error; err != nil {
		return nil, 0, 0, fmt.Errorf("list school venue stats: %w", err)
	}
	return rows, groupTotal, distinctTotal, nil
}

// ListFacultyForRanking loads all faculty in a snapshot with their school name
// and deduplicated DBLP publication counts across both the full snapshot and the
// requested period window [periodFrom..periodTo].
func (r *PublicationRepository) ListFacultyForRanking(ctx context.Context, snapshotDate time.Time, periodFrom, periodTo uint16) ([]FacultyRankingRow, map[string][]model.FacultyResearchEvidence, error) {
	dateStr := snapshotDate.Format("2006-01-02")

	pubStatsSubquery := r.db.Table("faculty_publications AS fp").
		Select(
			"fp.faculty_id, "+
				"COUNT(DISTINCT fp.dblp_key) AS total_snapshot_pubs, "+
				"COUNT(DISTINCT CASE WHEN COALESCE(fp.source_metadata->>'$.kind','published')='published' AND COALESCE(JSON_VALUE(fp.source_metadata,'$.year' RETURNING UNSIGNED),p.publication_year) BETWEEN ? AND ? THEN fp.dblp_key ELSE NULL END) AS period_pubs",
			periodFrom, periodTo,
		).
		Joins("JOIN publications AS p ON p.snapshot_date = fp.snapshot_date AND p.dblp_key = fp.dblp_key").
		Where("fp.snapshot_date = ?", dateStr).
		Group("fp.faculty_id")

	var rows []FacultyRankingRow
	if err := r.db.WithContext(ctx).
		Table("faculty AS f").
		Select("f.*, s.name_en AS school_name_en, COALESCE(ps.total_snapshot_pubs, 0) AS total_snapshot_pubs, COALESCE(ps.period_pubs, 0) AS period_pubs").
		Joins("JOIN schools AS s ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key").
		Joins("LEFT JOIN (?) AS ps ON ps.faculty_id = f.faculty_id", pubStatsSubquery).
		Where("f.snapshot_date = ?", dateStr).
		Order("f.name ASC, f.faculty_id ASC").
		Scan(&rows).Error; err != nil {
		return nil, nil, fmt.Errorf("list faculty for ranking: %w", err)
	}

	var evidence []model.FacultyResearchEvidence
	if err := r.db.WithContext(ctx).
		Where("snapshot_date = ?", dateStr).
		Order("faculty_id ASC, evidence_kind ASC, source_position ASC").
		Find(&evidence).Error; err != nil {
		return nil, nil, fmt.Errorf("list ranking research evidence: %w", err)
	}

	evMap := make(map[string][]model.FacultyResearchEvidence, len(rows))
	for _, e := range evidence {
		evMap[e.FacultyID] = append(evMap[e.FacultyID], e)
	}
	return rows, evMap, nil
}
