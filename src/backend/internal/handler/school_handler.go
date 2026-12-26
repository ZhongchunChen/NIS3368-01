package handler

import (
	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// SchoolHandler serves snapshot discovery and school directory/detail endpoints.
type SchoolHandler struct {
	snapshots *service.SnapshotService
	schools   *service.SchoolService
}

func NewSchoolHandler(snapshots *service.SnapshotService, schools *service.SchoolService) *SchoolHandler {
	return &SchoolHandler{
		snapshots: snapshots,
		schools:   schools,
	}
}

// ListSnapshots serves GET /api/v1/snapshots.
func (h *SchoolHandler) ListSnapshots(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	dto, err := h.snapshots.ListSnapshots(c.Request.Context())
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}

// ListSchools serves GET /api/v1/schools.
func (h *SchoolHandler) ListSchools(c *gin.Context) {
	if !ValidateAllowedParams(c, "snapshot_date", "school_key", "q", "sort", "page", "page_size") {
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

	rawQ, ok := SingleParam(c, "q")
	if !ok {
		return
	}
	q, ok := ValidateText(c, rawQ, "q", 120, true)
	if !ok {
		return
	}

	sortBy, ok := SingleParam(c, "sort")
	if !ok {
		return
	}
	if sortBy != "" && sortBy != "rank" && sortBy != "name" {
		response.BadRequest(c, response.CodeInvalidParam, "sort must be rank or name")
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

	dto, err := h.schools.ListSchools(c.Request.Context(), service.SchoolListInput{
		SnapshotDate: snapshotDate,
		SchoolKey:    schoolKey,
		Query:        q,
		Sort:         sortBy,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}

// GetSchool serves GET /api/v1/schools/:school_key.
func (h *SchoolHandler) GetSchool(c *gin.Context) {
	if !ValidateAllowedParams(c, "snapshot_date") {
		return
	}
	schoolKey := c.Param("school_key")
	if !IsValidSlug(schoolKey) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid school_key parameter")
		return
	}

	snapshotDate, ok := SingleParam(c, "snapshot_date")
	if !ok {
		return
	}

	dto, err := h.schools.GetSchoolByKey(c.Request.Context(), snapshotDate, schoolKey)
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}
