package handler

import (
	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// RankingHandler serves GET /api/v1/rankings aligned with docs/frontend/api.md.
type RankingHandler struct {
	rankings *service.RankingService
}

func NewRankingHandler(rankings *service.RankingService) *RankingHandler {
	return &RankingHandler{rankings: rankings}
}

func (h *RankingHandler) GetRankings(c *gin.Context) {
	if !ValidateAllowedParams(c, "field", "region", "period", "sort", "order", "page", "page_size", "snapshot_date") {
		return
	}

	rawField, ok := SingleParam(c, "field")
	if !ok {
		return
	}
	field, ok := ValidateText(c, rawField, "field", 64, true)
	if !ok {
		return
	}

	rawRegion, ok := SingleParam(c, "region")
	if !ok {
		return
	}
	region, ok := ValidateText(c, rawRegion, "region", 64, true)
	if !ok {
		return
	}

	period, ok := SingleParam(c, "period")
	if !ok {
		return
	}
	if period != "" && period != "all" && period != "recent" {
		response.BadRequest(c, response.CodeInvalidParam, "period must be all or recent")
		return
	}

	sortBy, ok := SingleParam(c, "sort")
	if !ok {
		return
	}
	if sortBy != "" {
		switch sortBy {
		case "rank", "name", "school", "academicField", "publications", "citations", "rankScore":
		default:
			response.BadRequest(c, response.CodeInvalidParam, "sort is not an allowed ranking sort key")
			return
		}
	}

	order, ok := SingleParam(c, "order")
	if !ok {
		return
	}
	if order != "" && order != "asc" && order != "desc" {
		response.BadRequest(c, response.CodeInvalidParam, "order must be asc or desc")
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

	dto, err := h.rankings.GetRankings(c.Request.Context(), service.RankingInput{
		SnapshotDate: snapshotDate,
		Field:        field,
		Region:       region,
		Period:       period,
		Sort:         sortBy,
		Order:        order,
		Page:         page,
		PageSize:     pageSize,
	})
	if err != nil {
		handleSnapshotOrLookupError(c, err)
		return
	}
	response.OK(c, dto)
}
