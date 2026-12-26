package handler

import (
	"strconv"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// PublicationHandler serves GET /api/v1/publications and GET /api/v1/stats/venues.
type PublicationHandler struct {
	publications *service.PublicationService
}

func NewPublicationHandler(publications *service.PublicationService) *PublicationHandler {
	return &PublicationHandler{publications: publications}
}

func parseOptionalYear(c *gin.Context, name string) (*uint16, bool) {
	raw, ok := SingleParam(c, name)
	if !ok {
		return nil, false
	}
	if raw == "" {
		return nil, true
	}
	yr, err := strconv.Atoi(raw)
	if err != nil || yr < 1950 || yr > 2100 {
		response.BadRequest(c, response.CodeInvalidParam, "invalid "+name+" parameter")
		return nil, false
	}
	v := uint16(yr)
	return &v, true
}

// ListPublications serves GET /api/v1/publications.
func (h *PublicationHandler) ListPublications(c *gin.Context) {
	if !ValidateAllowedParams(c, "snapshot_date", "venue", "year_from", "year_to", "school_key", "faculty_id", "q", "page", "page_size") {
		return
	}

	snapshotDate, ok := SingleParam(c, "snapshot_date")
	if !ok {
		return
	}

	rawVenue, ok := SingleParam(c, "venue")
	if !ok {
		return
	}
	venue, ok := ValidateText(c, rawVenue, "venue", 120, true)
	if !ok {
		return
	}

	yearFrom, ok := parseOptionalYear(c, "year_from")
	if !ok {
		return
	}
	yearTo, ok := parseOptionalYear(c, "year_to")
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

	facultyID, ok := SingleParam(c, "faculty_id")
	if !ok {
		return
	}
	if facultyID != "" && !IsValidSlug(facultyID) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid faculty_id parameter")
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

	page, ok := ParsePage(c, 1)
	if !ok {
		return
	}
	pageSize, ok := ParsePageSize(c, DefaultPageSize, MaxPageSize)
	if !ok {
		return
	}

	dto, err := h.publications.ListPublications(c.Request.Context(), service.PublicationListInput{
		SnapshotDate: snapshotDate,
		Venue:        venue,
		YearFrom:     yearFrom,
		YearTo:       yearTo,
		SchoolKey:    schoolKey,
		FacultyID:    facultyID,
		Query:        q,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}

// GetVenueStats serves GET /api/v1/stats/venues.
func (h *PublicationHandler) GetVenueStats(c *gin.Context) {
	if !ValidateAllowedParams(c, "snapshot_date", "venue", "school_key", "year_from", "year_to", "page", "page_size") {
		return
	}

	snapshotDate, ok := SingleParam(c, "snapshot_date")
	if !ok {
		return
	}

	rawVenue, ok := SingleParam(c, "venue")
	if !ok {
		return
	}
	venue, ok := ValidateText(c, rawVenue, "venue", 120, true)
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

	yearFrom, ok := parseOptionalYear(c, "year_from")
	if !ok {
		return
	}
	yearTo, ok := parseOptionalYear(c, "year_to")
	if !ok {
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

	dto, err := h.publications.GetVenueStats(c.Request.Context(), service.VenueStatsInput{
		SnapshotDate: snapshotDate,
		Venue:        venue,
		SchoolKey:    schoolKey,
		YearFrom:     yearFrom,
		YearTo:       yearTo,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}
