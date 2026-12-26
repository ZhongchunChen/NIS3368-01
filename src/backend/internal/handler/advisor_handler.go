package handler

import (
	"errors"
	"strconv"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// AdvisorHandler serves GET /api/v1/advisors and GET /api/v1/advisors/:id.
type AdvisorHandler struct {
	faculty *service.FacultyService
}

func NewAdvisorHandler(faculty *service.FacultyService) *AdvisorHandler {
	return &AdvisorHandler{faculty: faculty}
}

// ListAdvisors serves GET /api/v1/advisors aligned with docs/frontend/api.md
// and docs/jiaoliu_agent.md.
func (h *AdvisorHandler) ListAdvisors(c *gin.Context) {
	if !ValidateAllowedParams(c,
		"q", "school", "college", "major", "id", "sort", "page",
		"page_size", "snapshot_date", "school_key", "role_group",
		"research_q", "evidence_kind",
		"admission_degree", "admission_year", "admission_year_basis", "admission_status",
		"venue_code",
	) {
		return
	}

	rawQ, ok := SingleParam(c, "q")
	if !ok {
		return
	}
	q, ok := ValidateText(c, rawQ, "q", 120, true)
	if !ok {
		return
	}

	school, ok := SingleParam(c, "school")
	if !ok {
		return
	}
	school, ok = ValidateText(c, school, "school", 255, true)
	if !ok {
		return
	}

	college, ok := SingleParam(c, "college")
	if !ok {
		return
	}
	college, ok = ValidateText(c, college, "college", 120, true)
	if !ok {
		return
	}

	majors := c.Request.URL.Query()["major"]
	for _, m := range majors {
		if _, valid := ValidateText(c, m, "major", 64, true); !valid {
			return
		}
	}

	ids := c.Request.URL.Query()["id"]
	for _, id := range ids {
		if !IsValidSlug(id) {
			response.BadRequest(c, response.CodeInvalidParam, "invalid advisor id parameter")
			return
		}
	}

	sortBy, ok := SingleParam(c, "sort")
	if !ok {
		return
	}
	if sortBy != "" && sortBy != "relevance" && sortBy != "citations" && sortBy != "publications" && sortBy != "name" {
		response.BadRequest(c, response.CodeInvalidParam, "sort is not an allowed value")
		return
	}

	page, ok := ParsePage(c, 1)
	if !ok {
		return
	}
	pageSize, ok := ParsePageSize(c, DefaultPageSize, MaxPageSize)
	if !ok {
		return
	}

	snapshotDate, ok := SingleParam(c, "snapshot_date")
	if !ok {
		return
	}

	schoolKey, ok := SingleParam(c, "school_key")
	if !ok {
		return
	}
	if schoolKey != "" && !IsValidSlug(schoolKey) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid school_key parameter")
		return
	}

	rawRoleGroup, ok := SingleParam(c, "role_group")
	if !ok {
		return
	}
	roleGroup, ok := ValidateText(c, rawRoleGroup, "role_group", 48, true)
	if !ok {
		return
	}

	rawResearchQ, ok := SingleParam(c, "research_q")
	if !ok {
		return
	}
	researchQ, ok := ValidateText(c, rawResearchQ, "research_q", 120, true)
	if !ok {
		return
	}

	evidenceKind, ok := SingleParam(c, "evidence_kind")
	if !ok {
		return
	}
	if evidenceKind != "" {
		switch evidenceKind {
		case model.EvidenceKindOfficialTopic,
			model.EvidenceKindResearchStatement,
			model.EvidenceKindCuratedResearch,
			model.EvidenceKindPaperTopic,
			model.EvidenceKindCSRankingsArea:
		default:
			response.BadRequest(c, response.CodeInvalidParam, "invalid evidence_kind parameter")
			return
		}
	}

	rawAdmDegree, ok := SingleParam(c, "admission_degree")
	if !ok {
		return
	}
	admDegree, ok := ValidateText(c, rawAdmDegree, "admission_degree", 48, true)
	if !ok {
		return
	}

	rawAdmYear, ok := SingleParam(c, "admission_year")
	if !ok {
		return
	}
	var admYear *uint16
	if rawAdmYear != "" {
		yr, err := strconv.Atoi(rawAdmYear)
		if err != nil || yr < 2000 || yr > 2100 {
			response.BadRequest(c, response.CodeInvalidParam, "invalid admission_year parameter")
			return
		}
		v := uint16(yr)
		admYear = &v
	}

	rawAdmBasis, ok := SingleParam(c, "admission_year_basis")
	if !ok {
		return
	}
	admBasis, ok := ValidateText(c, rawAdmBasis, "admission_year_basis", 48, true)
	if !ok {
		return
	}

	rawAdmStatus, ok := SingleParam(c, "admission_status")
	if !ok {
		return
	}
	admStatus, ok := ValidateText(c, rawAdmStatus, "admission_status", 64, true)
	if !ok {
		return
	}

	venueCode, ok := SingleParam(c, "venue_code")
	if !ok {
		return
	}
	if venueCode != "" && !IsValidSlug(venueCode) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid venue_code parameter")
		return
	}

	dto, err := h.faculty.ListAdvisors(c.Request.Context(), service.AdvisorListInput{
		SnapshotDate:       snapshotDate,
		Query:              q,
		School:             school,
		College:            college,
		Majors:             majors,
		IDs:                ids,
		Sort:               sortBy,
		Page:               page,
		PageSize:           pageSize,
		SchoolKey:          schoolKey,
		RoleGroup:          roleGroup,
		ResearchQuery:      researchQ,
		EvidenceKind:       evidenceKind,
		AdmissionDegree:    admDegree,
		AdmissionYear:      admYear,
		AdmissionYearBasis: admBasis,
		AdmissionStatus:    admStatus,
		VenueCode:          venueCode,
	})
	if err != nil {
		handleAdvisorError(c, err)
		return
	}
	response.OK(c, dto)
}

// GetAdvisor serves GET /api/v1/advisors/:id.
func (h *AdvisorHandler) GetAdvisor(c *gin.Context) {
	if !ValidateAllowedParams(c, "snapshot_date") {
		return
	}

	advisorID := c.Param("id")
	if !IsValidSlug(advisorID) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid advisor id")
		return
	}

	snapshotDate, ok := SingleParam(c, "snapshot_date")
	if !ok {
		return
	}

	dto, err := h.faculty.GetAdvisorByID(c.Request.Context(), snapshotDate, advisorID)
	if err != nil {
		handleAdvisorError(c, err)
		return
	}
	response.OK(c, dto)
}

func handleAdvisorError(c *gin.Context, err error) {
	if errors.Is(err, service.ErrAdvisorNotFound) {
		response.NotFound(c, response.CodeAdvisorNotFound, "advisor not found")
		return
	}
	handleSnapshotOrLookupError(c, err)
}
