package handler

import (
	"errors"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// FilterHandler serves GET /api/v1/filters aligned with docs/frontend/api.md.
type FilterHandler struct {
	schools *service.SchoolService
}

func NewFilterHandler(schools *service.SchoolService) *FilterHandler {
	return &FilterHandler{schools: schools}
}

func (h *FilterHandler) GetFilters(c *gin.Context) {
	if !ValidateAllowedParams(c, "snapshot_date") {
		return
	}
	snapshotDate, ok := SingleParam(c, "snapshot_date")
	if !ok {
		return
	}

	dto, err := h.schools.GetFilters(c.Request.Context(), snapshotDate)
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}

func handleSnapshotOrLookupError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, service.ErrInvalidSnapshotDate):
		response.BadRequest(c, response.CodeInvalidParam, "invalid snapshot_date; expected YYYY-MM-DD")
	case errors.Is(err, service.ErrInvalidParameter):
		response.BadRequest(c, response.CodeInvalidParam, "invalid query parameter")
	case errors.Is(err, service.ErrSnapshotNotFound):
		response.NotFound(c, response.CodeNotFound, "snapshot not found")
	case errors.Is(err, service.ErrSchoolNotFound):
		response.NotFound(c, response.CodeNotFound, "school not found")
	default:
		response.InternalError(c, "internal server error")
	}
}
