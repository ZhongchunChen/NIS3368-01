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

// FacultyFilter defines validated, snapshot-scoped criteria for querying advisors.
type FacultyFilter struct {
	SnapshotDate       time.Time
	IDs                []string
	SchoolNameEN       string
	SchoolKey          string
	RoleGroup          string
	QueryTerms         []string
	ResearchQuery      string
	EvidenceKind       string
	AdmissionDegree    string
	AdmissionYear      *uint16
	AdmissionYearBasis string
	AdmissionStatus    string
	VenueCode          string
	Sort               string // "relevance", "citations", "publications", "name"
	Page               int
	PageSize           int
}

// FacultyWithSchool pairs a faculty row with its parent school's display name.
type FacultyWithSchool struct {
	model.Faculty
	SchoolNameEN string `gorm:"column:school_name_en"`
}

// FacultyHydration holds batched child records for a page of faculty IDs.
type FacultyHydration struct {
	EvidenceByFaculty     map[string][]model.FacultyResearchEvidence
	AdmissionsByFaculty   map[string][]model.FacultyAdmissionNotice
	PublicationsByFaculty map[string][]model.Publication
}

// FacultyRepository provides snapshot-bound read access to `faculty` and related tables.
type FacultyRepository struct {
	db *gorm.DB
}

func NewFacultyRepository(db *gorm.DB) *FacultyRepository {
	return &FacultyRepository{db: db}
}

// ListFaculty queries paginated faculty records for a single snapshot_date.
func (r *FacultyRepository) ListFaculty(ctx context.Context, filter FacultyFilter) ([]FacultyWithSchool, int64, error) {
	dateStr := filter.SnapshotDate.Format("2006-01-02")

	base := r.db.WithContext(ctx).
		Table("faculty AS f").
		Joins("JOIN schools AS s ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key").
		Where("f.snapshot_date = ?", dateStr)

	if len(filter.IDs) > 0 {
		base = base.Where("f.faculty_id IN ?", filter.IDs)
	}
	if filter.SchoolNameEN != "" {
		base = base.Where("s.name_en = ?", filter.SchoolNameEN)
	}
	if filter.SchoolKey != "" {
		base = base.Where("f.school_key = ?", filter.SchoolKey)
	}
	if filter.RoleGroup != "" {
		base = base.Where("f.role_group = ?", filter.RoleGroup)
	}

	if filter.ResearchQuery != "" || filter.EvidenceKind != "" {
		sub := "EXISTS (SELECT 1 FROM faculty_research_evidence AS re WHERE re.snapshot_date = f.snapshot_date AND re.faculty_id = f.faculty_id"
		args := []any{}
		if filter.EvidenceKind != "" {
			sub += " AND re.evidence_kind = ?"
			args = append(args, filter.EvidenceKind)
		}
		if filter.ResearchQuery != "" {
			sub += " AND LOWER(re.evidence_text) LIKE ? ESCAPE '\\\\'"
			args = append(args, "%"+escapeLike(strings.ToLower(filter.ResearchQuery))+"%")
		}
		sub += ")"
		base = base.Where(sub, args...)
	}

	if filter.AdmissionDegree != "" || filter.AdmissionYear != nil || filter.AdmissionYearBasis != "" || filter.AdmissionStatus != "" {
		sub := "EXISTS (SELECT 1 FROM faculty_admission_notices AS an WHERE an.snapshot_date = f.snapshot_date AND an.faculty_id = f.faculty_id"
		args := []any{}
		if filter.AdmissionDegree != "" {
			sub += " AND LOWER(an.degree) = ?"
			args = append(args, strings.ToLower(filter.AdmissionDegree))
		}
		if filter.AdmissionYear != nil {
			sub += " AND an.notice_year = ?"
			args = append(args, *filter.AdmissionYear)
		}
		if filter.AdmissionYearBasis != "" {
			sub += " AND an.year_basis = ?"
			args = append(args, filter.AdmissionYearBasis)
		}
		if filter.AdmissionStatus != "" {
			sub += " AND LOWER(an.status) = ?"
			args = append(args, strings.ToLower(filter.AdmissionStatus))
		}
		sub += ")"
		base = base.Where(sub, args...)
	}

	if filter.VenueCode != "" {
		base = base.Where(
			"EXISTS (SELECT 1 FROM faculty_venue_counts AS vc WHERE vc.snapshot_date = f.snapshot_date AND vc.faculty_id = f.faculty_id AND vc.venue_code = ?)",
			filter.VenueCode,
		)
	}

	for _, term := range filter.QueryTerms {
		lowerTerm := strings.ToLower(strings.TrimSpace(term))
		if lowerTerm == "" {
			continue
		}
		if lowerTerm == model.DefaultSnapshotMajor || lowerTerm == model.DefaultSnapshotRegion {
			continue
		}
		pattern := "%" + escapeLike(lowerTerm) + "%"

		clause := "(LOWER(f.name) LIKE ? ESCAPE '\\\\'" +
			" OR LOWER(s.name_en) LIKE ? ESCAPE '\\\\'" +
			" OR LOWER(s.name_zh) LIKE ? ESCAPE '\\\\'" +
			" OR LOWER(s.short_name) LIKE ? ESCAPE '\\\\'" +
			" OR EXISTS (SELECT 1 FROM faculty_research_evidence AS qe WHERE qe.snapshot_date = f.snapshot_date AND qe.faculty_id = f.faculty_id AND LOWER(qe.evidence_text) LIKE ? ESCAPE '\\\\')" +
			" OR EXISTS (SELECT 1 FROM faculty_publications AS qfp JOIN publications AS qp ON qp.snapshot_date = qfp.snapshot_date AND qp.dblp_key = qfp.dblp_key WHERE qfp.snapshot_date = f.snapshot_date AND qfp.faculty_id = f.faculty_id AND LOWER(qp.title) LIKE ? ESCAPE '\\\\')"
		args := []any{pattern, pattern, pattern, pattern, pattern, pattern}

		// Expand Chinese UI field labels (e.g. "自然语言处理") to their English research aliases.
		if aliases := matchingFieldAliases(lowerTerm); len(aliases) > 0 {
			aliasConds := make([]string, 0, len(aliases))
			for _, alias := range aliases {
				aliasConds = append(aliasConds, "LOWER(ae.evidence_text) LIKE ? ESCAPE '\\\\'")
				args = append(args, "%"+escapeLike(strings.ToLower(alias))+"%")
			}
			clause += " OR EXISTS (SELECT 1 FROM faculty_research_evidence AS ae WHERE ae.snapshot_date = f.snapshot_date AND ae.faculty_id = f.faculty_id AND (" + strings.Join(aliasConds, " OR ") + "))"
		}
		clause += ")"
		base = base.Where(clause, args...)
	}

	var total int64
	if err := base.Session(&gorm.Session{}).Count(&total).Error; err != nil {
		return nil, 0, fmt.Errorf("count faculty: %w", err)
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

	query := base.Session(&gorm.Session{}).Select("f.*, s.name_en AS school_name_en")

	switch filter.Sort {
	case "name":
		query = query.Order("f.name ASC, f.faculty_id ASC")
	case "citations":
		query = query.Order("f.scholar_total_citations IS NULL ASC, f.scholar_total_citations DESC, f.name ASC, f.faculty_id ASC")
	case "publications":
		pubCountSubquery := r.db.Table("faculty_publications").
			Select("faculty_id, COUNT(DISTINCT CASE WHEN COALESCE(source_metadata->>'$.kind','published')='published' THEN dblp_key END) AS pub_cnt").
			Where("snapshot_date = ?", dateStr).
			Group("faculty_id")
		query = query.
			Joins("LEFT JOIN (?) AS pc ON pc.faculty_id = f.faculty_id", pubCountSubquery).
			Order("(CASE WHEN COALESCE(pc.pub_cnt, 0) > 0 OR f.dblp_indexed_total IS NOT NULL THEN 0 ELSE 1 END) ASC, COALESCE(pc.pub_cnt, 0) DESC, f.name ASC, f.faculty_id ASC")
	default:
		query = query.Order("s.us_news_rank ASC, s.source_rank_row ASC, f.name ASC, f.faculty_id ASC")
	}

	var rows []FacultyWithSchool
	if err := query.Offset(offset).Limit(pageSize).Scan(&rows).Error; err != nil {
		return nil, 0, fmt.Errorf("list faculty: %w", err)
	}
	return rows, total, nil
}

// GetFacultyByID retrieves a single faculty record with its school name for a snapshot.
func (r *FacultyRepository) GetFacultyByID(ctx context.Context, snapshotDate time.Time, facultyID string) (*FacultyWithSchool, error) {
	var row FacultyWithSchool
	err := r.db.WithContext(ctx).
		Table("faculty AS f").
		Select("f.*, s.name_en AS school_name_en").
		Joins("JOIN schools AS s ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key").
		Where("f.snapshot_date = ? AND f.faculty_id = ?", snapshotDate.Format("2006-01-02"), facultyID).
		Take(&row).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("get faculty by id: %w", err)
	}
	return &row, nil
}

// HydrateFaculty fetches research evidence, admission notices, and linked
// publications in 3 batched queries for the given faculty IDs within snapshotDate.
func (r *FacultyRepository) HydrateFaculty(ctx context.Context, snapshotDate time.Time, facultyIDs []string) (FacultyHydration, error) {
	result := FacultyHydration{
		EvidenceByFaculty:     make(map[string][]model.FacultyResearchEvidence, len(facultyIDs)),
		AdmissionsByFaculty:   make(map[string][]model.FacultyAdmissionNotice, len(facultyIDs)),
		PublicationsByFaculty: make(map[string][]model.Publication, len(facultyIDs)),
	}
	if len(facultyIDs) == 0 {
		return result, nil
	}

	dateStr := snapshotDate.Format("2006-01-02")

	var evidence []model.FacultyResearchEvidence
	if err := r.db.WithContext(ctx).
		Where("snapshot_date = ? AND faculty_id IN ?", dateStr, facultyIDs).
		Order("faculty_id ASC, evidence_kind ASC, source_position ASC").
		Find(&evidence).Error; err != nil {
		return FacultyHydration{}, fmt.Errorf("hydrate research evidence: %w", err)
	}
	for _, e := range evidence {
		result.EvidenceByFaculty[e.FacultyID] = append(result.EvidenceByFaculty[e.FacultyID], e)
	}

	var notices []model.FacultyAdmissionNotice
	if err := r.db.WithContext(ctx).
		Where("snapshot_date = ? AND faculty_id IN ?", dateStr, facultyIDs).
		Order("faculty_id ASC, source_position ASC").
		Find(&notices).Error; err != nil {
		return FacultyHydration{}, fmt.Errorf("hydrate admission notices: %w", err)
	}
	for _, n := range notices {
		result.AdmissionsByFaculty[n.FacultyID] = append(result.AdmissionsByFaculty[n.FacultyID], n)
	}

	type joinedPublication struct {
		FacultyID string `gorm:"column:faculty_id"`
		model.Publication
	}
	var joinedPubs []joinedPublication
	if err := r.db.WithContext(ctx).
		Table("faculty_publications AS fp").
		Select("fp.faculty_id, p.snapshot_date, p.dblp_key, COALESCE(JSON_VALUE(fp.source_metadata,'$.year' RETURNING UNSIGNED),p.publication_year) AS publication_year, COALESCE(fp.source_metadata->>'$.title',p.title) AS title, COALESCE(fp.source_metadata->>'$.venue',p.venue) AS venue, IF(fp.source_metadata IS NULL,p.url,JSON_VALUE(fp.source_metadata,'$.url' RETURNING CHAR(2048))) AS url, COALESCE(fp.source_metadata->>'$.kind','') AS work_kind").
		Joins("JOIN publications AS p ON p.snapshot_date = fp.snapshot_date AND p.dblp_key = fp.dblp_key").
		Where("fp.snapshot_date = ? AND fp.faculty_id IN ?", dateStr, facultyIDs).
		Order("fp.faculty_id ASC, p.publication_year DESC, p.dblp_key ASC").
		Scan(&joinedPubs).Error; err != nil {
		return FacultyHydration{}, fmt.Errorf("hydrate publications: %w", err)
	}
	for _, jp := range joinedPubs {
		result.PublicationsByFaculty[jp.FacultyID] = append(result.PublicationsByFaculty[jp.FacultyID], jp.Publication)
	}

	return result, nil
}

func matchingFieldAliases(lowerTerm string) []string {
	var aliases []string
	for _, field := range model.AcademicFieldOrder {
		if strings.Contains(strings.ToLower(field), lowerTerm) {
			aliases = append(aliases, model.AcademicFieldAliases[field]...)
		}
	}
	return aliases
}
