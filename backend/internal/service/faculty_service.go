package service

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

var ErrAdvisorNotFound = errors.New("advisor not found")

var validAdvisorSorts = map[string]struct{}{
	"relevance":    {},
	"citations":    {},
	"publications": {},
	"name":         {},
}

var validEvidenceKinds = map[string]struct{}{
	model.EvidenceKindOfficialTopic:     {},
	model.EvidenceKindResearchStatement: {},
	model.EvidenceKindCuratedResearch:   {},
	model.EvidenceKindPaperTopic:        {},
	model.EvidenceKindCSRankingsArea:    {},
}

// FacultyStore is the storage contract needed by FacultyService.
type FacultyStore interface {
	ListFaculty(ctx context.Context, filter repository.FacultyFilter) ([]repository.FacultyWithSchool, int64, error)
	GetFacultyByID(ctx context.Context, snapshotDate time.Time, facultyID string) (*repository.FacultyWithSchool, error)
	HydrateFaculty(ctx context.Context, snapshotDate time.Time, facultyIDs []string) (repository.FacultyHydration, error)
}

// AdvisorListInput holds validated query criteria for GET /api/v1/advisors.
type AdvisorListInput struct {
	SnapshotDate       string
	Query              string
	School             string
	College            string
	Majors             []string
	IDs                []string
	Sort               string
	Page               int
	PageSize           int
	SchoolKey          string
	RoleGroup          string
	ResearchQuery      string
	EvidenceKind       string
	AdmissionDegree    string
	AdmissionYear      *uint16
	AdmissionYearBasis string
	AdmissionStatus    string
	VenueCode          string
}

// AdvisorListDTO matches docs/frontend/api.md (`{items, total, page, pageSize}`)
// plus the resolved snapshotDate.
type AdvisorListDTO struct {
	Items        []model.AdvisorDTO `json:"items"`
	Total        int64              `json:"total"`
	Page         int                `json:"page"`
	PageSize     int                `json:"pageSize"`
	SnapshotDate string             `json:"snapshotDate"`
}

// FacultyService implements advisor directory search and detail retrieval.
type FacultyService struct {
	snapshots *SnapshotService
	schools   SchoolStore
	faculty   FacultyStore
}

func NewFacultyService(snapshots *SnapshotService, schools SchoolStore, faculty FacultyStore) *FacultyService {
	return &FacultyService{
		snapshots: snapshots,
		schools:   schools,
		faculty:   faculty,
	}
}

// ListAdvisors resolves the active snapshot, enforces filter dictionary values,
// queries matching faculty, and returns strictly whitelisted AdvisorDTO items.
func (s *FacultyService) ListAdvisors(ctx context.Context, input AdvisorListInput) (AdvisorListDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, input.SnapshotDate)
	if err != nil {
		return AdvisorListDTO{}, err
	}

	// Validate enum filter values against the active snapshot's filter dictionary.
	if input.School != "" {
		allowedSchools, err := s.schools.ListAllSchoolNames(ctx, snap.SnapshotDate)
		if err != nil {
			return AdvisorListDTO{}, err
		}
		found := false
		for _, name := range allowedSchools {
			if model.CleanText(name, 255) == input.School {
				found = true
				break
			}
		}
		if !found {
			return AdvisorListDTO{}, ErrInvalidParameter
		}
	}

	// US CS snapshots do not define college subdivisions; non-empty values are invalid.
	if input.College != "" {
		return AdvisorListDTO{}, ErrInvalidParameter
	}

	if len(input.Majors) > 0 {
		seen := make(map[string]struct{}, len(input.Majors))
		for _, m := range input.Majors {
			if m != model.DefaultSnapshotMajor {
				return AdvisorListDTO{}, ErrInvalidParameter
			}
			if _, dup := seen[m]; dup {
				return AdvisorListDTO{}, ErrInvalidParameter
			}
			seen[m] = struct{}{}
		}
	}

	sortBy := input.Sort
	if sortBy == "" {
		sortBy = "relevance"
	}
	if _, ok := validAdvisorSorts[sortBy]; !ok {
		return AdvisorListDTO{}, ErrInvalidParameter
	}

	if input.EvidenceKind != "" {
		if _, ok := validEvidenceKinds[input.EvidenceKind]; !ok {
			return AdvisorListDTO{}, ErrInvalidParameter
		}
	}

	page := input.Page
	if page < 1 {
		page = 1
	}
	pageSize := input.PageSize
	if pageSize < 1 {
		pageSize = 30
	}

	rows, total, err := s.faculty.ListFaculty(ctx, repository.FacultyFilter{
		SnapshotDate:       snap.SnapshotDate,
		IDs:                dedupeStrings(input.IDs),
		SchoolNameEN:       input.School,
		SchoolKey:          input.SchoolKey,
		RoleGroup:          input.RoleGroup,
		QueryTerms:         strings.Fields(input.Query),
		ResearchQuery:      input.ResearchQuery,
		EvidenceKind:       input.EvidenceKind,
		AdmissionDegree:    input.AdmissionDegree,
		AdmissionYear:      input.AdmissionYear,
		AdmissionYearBasis: input.AdmissionYearBasis,
		AdmissionStatus:    input.AdmissionStatus,
		VenueCode:          input.VenueCode,
		Sort:               sortBy,
		Page:               page,
		PageSize:           pageSize,
	})
	if err != nil {
		return AdvisorListDTO{}, err
	}

	facultyIDs := make([]string, 0, len(rows))
	for _, row := range rows {
		facultyIDs = append(facultyIDs, row.FacultyID)
	}

	hydration, err := s.faculty.HydrateFaculty(ctx, snap.SnapshotDate, facultyIDs)
	if err != nil {
		return AdvisorListDTO{}, err
	}

	items := make([]model.AdvisorDTO, 0, len(rows))
	for _, row := range rows {
		items = append(items, model.BuildAdvisorDTO(
			row.Faculty,
			row.SchoolNameEN,
			hydration.EvidenceByFaculty[row.FacultyID],
			hydration.AdmissionsByFaculty[row.FacultyID],
			hydration.PublicationsByFaculty[row.FacultyID],
		))
	}

	return AdvisorListDTO{
		Items:        items,
		Total:        total,
		Page:         page,
		PageSize:     pageSize,
		SnapshotDate: model.FormatDate(snap.SnapshotDate),
	}, nil
}

// GetAdvisorByID fetches a single whitelisted AdvisorDTO bound to the resolved snapshot.
func (s *FacultyService) GetAdvisorByID(ctx context.Context, rawSnapshotDate, facultyID string) (model.AdvisorDTO, error) {
	snap, err := s.snapshots.ResolveSnapshot(ctx, rawSnapshotDate)
	if err != nil {
		return model.AdvisorDTO{}, err
	}

	row, err := s.faculty.GetFacultyByID(ctx, snap.SnapshotDate, facultyID)
	if errors.Is(err, repository.ErrNotFound) {
		return model.AdvisorDTO{}, ErrAdvisorNotFound
	}
	if err != nil {
		return model.AdvisorDTO{}, err
	}

	hydration, err := s.faculty.HydrateFaculty(ctx, snap.SnapshotDate, []string{row.FacultyID})
	if err != nil {
		return model.AdvisorDTO{}, err
	}

	return model.BuildAdvisorDTO(
		row.Faculty,
		row.SchoolNameEN,
		hydration.EvidenceByFaculty[row.FacultyID],
		hydration.AdmissionsByFaculty[row.FacultyID],
		hydration.PublicationsByFaculty[row.FacultyID],
	), nil
}

func dedupeStrings(in []string) []string {
	if len(in) == 0 {
		return nil
	}
	seen := make(map[string]struct{}, len(in))
	out := make([]string, 0, len(in))
	for _, v := range in {
		if _, ok := seen[v]; !ok {
			seen[v] = struct{}{}
			out = append(out, v)
		}
	}
	return out
}
