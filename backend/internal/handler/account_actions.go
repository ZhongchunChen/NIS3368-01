package handler

import (
	"errors"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
	"github.com/gin-gonic/gin"
	"gorm.io/gorm"
)

func (h *AuthHandler) ResetRequest(c *gin.Context) {
	var input struct{ Email string }
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &input) {
		return
	}
	start := time.Now()
	_ = h.auth.RequestAction(c.Request.Context(), "", input.Email, mailer.Reset)
	// Equal response and a common minimum response time for unknown/blocked/limited accounts.
	time.Sleep(200*time.Millisecond - time.Since(start))
	response.OK(c, gin.H{"accepted": true})
}
func (h *AuthHandler) Resend(c *gin.Context) {
	var input struct{}
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &input) {
		return
	}
	u, _ := middleware.GetAuthUser(c)
	actionResponse(c, h.auth.RequestAction(c.Request.Context(), u.PublicID, "", mailer.Verify))
}
func (h *AuthHandler) Confirm(purpose string) gin.HandlerFunc {
	return func(c *gin.Context) {
		var req struct{ Token, NewPassword string }
		if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
			return
		}
		actionResponse(c, h.auth.ConfirmAction(c.Request.Context(), req.Token, req.NewPassword, purpose))
	}
}
func actionResponse(c *gin.Context, err error) {
	switch {
	case err == nil:
		response.OK(c, gin.H{"ok": true})
	case errors.Is(err, mailer.ErrLimit):
		response.TooManyRequests(c, "发送次数已达上限，请稍后再试。")
	case errors.Is(err, mailer.ErrInvalid) || errors.Is(err, gorm.ErrRecordNotFound):
		response.BadRequest(c, response.CodeInvalidField, "链接无效、已使用或已过期。")
	default:
		handleAuthError(c, err)
	}
}

type Feedback struct{ DB *gorm.DB }

func (f *Feedback) Create(c *gin.Context) {
	var input struct {
		Category, Subject, Body string
		Appointment             string `json:"appointment_id"`
	}
	if !middleware.DecodeStrictJSON(c, 16384, &input) {
		return
	}
	input.Subject = strings.TrimSpace(input.Subject)
	input.Body = strings.TrimSpace(input.Body)
	if (input.Category != "account" && input.Category != "correction" && input.Category != "suggestion" && input.Category != "other") || input.Subject == "" || input.Body == "" || utf8.RuneCountInString(input.Subject) > 180 || utf8.RuneCountInString(input.Body) > 4000 || len(input.Appointment) > 255 {
		response.BadRequest(c, response.CodeInvalidField, "请检查反馈分类、标题和正文。")
		return
	}
	u, _ := middleware.GetAuthUser(c)
	id := mailer.Random(16)
	err := f.DB.WithContext(c.Request.Context()).Transaction(func(tx *gorm.DB) error {
		var uid uint64
		if err := tx.Raw("SELECT id FROM users WHERE public_id=? AND status=1 AND deleted_at IS NULL FOR UPDATE", u.PublicID).Row().Scan(&uid); err != nil {
			return err
		}
		if err := tx.Exec("INSERT INTO feedback_tickets(id,owner_id,category,subject,advisor_appointment_id) VALUES(?,?,?,?,NULLIF(?,''))", id, uid, input.Category, input.Subject, input.Appointment).Error; err != nil {
			return err
		}
		return tx.Exec("INSERT INTO feedback_messages(ticket_id,source,body) VALUES(?,'user',?)", id, input.Body).Error
	})
	if err != nil {
		response.InternalError(c, "无法创建反馈")
		return
	}
	response.Created(c, gin.H{"id": id})
}
func (f *Feedback) Read(c *gin.Context) {
	u, _ := middleware.GetAuthUser(c)
	q := f.DB.WithContext(c.Request.Context()).Table("feedback_tickets t").Joins("JOIN users u ON t.owner_id=u.id").Where("u.public_id=? AND u.deleted_at IS NULL", u.PublicID)
	rows := []map[string]any{}
	if id := c.Param("id"); id != "" {
		q = q.Joins("JOIN feedback_messages m ON m.ticket_id=t.id").Where("t.id=? AND m.source<>'note'", id).Select("t.subject,t.status,m.source,m.body,m.created_at").Order("m.id")
	} else {
		q = q.Select("t.id,t.subject,t.category,t.status,t.updated_at").Order("t.updated_at DESC,t.id").Limit(50)
	}
	if err := q.Find(&rows).Error; err != nil {
		response.InternalError(c, "无法加载反馈")
		return
	}
	if len(rows) == 0 && c.Param("id") != "" {
		response.NotFound(c, response.CodeNotFound, "未找到工单")
		return
	}
	response.OK(c, gin.H{"items": rows})
}
