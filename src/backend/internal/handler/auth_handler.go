package handler

import (
	"errors"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// AuthHandler serves account registration, login, logout, profile, quota,
// password change, and soft-deletion.
type AuthHandler struct {
	captcha          captchaVerifier
	images           challengeStore
	auth             *service.AuthService
	quotas           *service.QuotaService
	maxJSONBodyBytes int64
}

func NewAuthHandler(auth *service.AuthService, maxJSONBodyBytes int64) *AuthHandler {
	return &AuthHandler{
		auth: auth, captcha: newCaptcha(),
		maxJSONBodyBytes: maxJSONBodyBytes,
	}
}

// WithQuotaService attaches an optional QuotaService for GET /api/v1/users/me/quota.
func (h *AuthHandler) WithQuotaService(quotas *service.QuotaService) *AuthHandler {
	h.quotas = quotas
	return h
}

type registerRequest struct {
	Captcha  string  `json:"captcha"`
	Email    *string `json:"email"`
	Password *string `json:"password"`
	Nickname *string `json:"nickname"`
}

type loginRequest struct {
	Captcha  string  `json:"captcha"`
	Email    *string `json:"email"`
	Password *string `json:"password"`
}

type changePasswordRequest struct {
	CurrentPassword *string `json:"currentPassword"`
	NewPassword     *string `json:"newPassword"`
}

// Register serves POST /api/v1/auth/register.
func (h *AuthHandler) Register(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}

	var req registerRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}
	if req.Email == nil || req.Password == nil {
		response.BadRequest(c, response.CodeInvalidField, "请填写邮箱和密码。")
		return
	}

	var nickname string
	if req.Nickname != nil {
		var ok bool
		nickname, ok = ValidateText(c, *req.Nickname, "nickname", 64, true)
		if !ok {
			return
		}
	}

	if !h.checkCaptcha(c, req.Captcha) {
		return
	}
	err := h.auth.Register(c.Request.Context(), service.RegisterInput{
		Email:    *req.Email,
		Password: *req.Password,
		Nickname: nickname,
		ClientIP: c.ClientIP(),
	})
	if err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, gin.H{"pending": true})
}

// Login serves POST /api/v1/auth/login.
func (h *AuthHandler) Login(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}

	var req loginRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}
	if req.Email == nil || req.Password == nil {
		response.BadRequest(c, response.CodeInvalidField, "请填写邮箱和密码。")
		return
	}

	if !h.checkCaptcha(c, req.Captcha) {
		return
	}
	res, err := h.auth.Login(c.Request.Context(), service.LoginInput{
		Email:    *req.Email,
		Password: *req.Password,
		ClientIP: c.ClientIP(),
	})
	if err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, res)
}

// Logout serves POST /api/v1/auth/logout (blacklists caller JWT jti in Redis).
func (h *AuthHandler) Logout(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "请先登录。")
		return
	}
	if err := h.auth.Logout(c.Request.Context(), caller); err != nil {
		response.InternalError(c, "failed to revoke token")
		return
	}
	response.OK(c, gin.H{"loggedOut": true})
}

// ChangePassword serves POST /api/v1/auth/change-password.
func (h *AuthHandler) ChangePassword(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "请先登录。")
		return
	}

	var req changePasswordRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}
	if req.CurrentPassword == nil || req.NewPassword == nil {
		response.BadRequest(c, response.CodeInvalidField, "请填写当前密码和新密码。")
		return
	}

	if err := h.auth.ChangePassword(c.Request.Context(), caller.PublicID, *req.CurrentPassword, *req.NewPassword); err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, gin.H{"passwordChanged": true})
}

// Me serves GET /api/v1/users/me.
func (h *AuthHandler) Me(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "请先登录。")
		return
	}
	profile, err := h.auth.GetProfile(c.Request.Context(), caller.PublicID)
	if err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, profile)
}

// MeQuota serves GET /api/v1/users/me/quota.
func (h *AuthHandler) MeQuota(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "请先登录。")
		return
	}
	if h.quotas == nil {
		response.ServiceUnavailable(c, "暂时无法查询配额。")
		return
	}
	profile, err := h.auth.GetProfile(c.Request.Context(), caller.PublicID)
	if err != nil {
		handleAuthError(c, err)
		return
	}
	status, err := h.quotas.Status(c.Request.Context(), caller.PublicID, profile.AIQuotaTier)
	if err != nil {
		response.ServiceUnavailable(c, "暂时无法查询配额。")
		return
	}
	response.OK(c, status)
}

// DeleteMe serves DELETE /api/v1/users/me (soft-deletes and rewrites email).
func (h *AuthHandler) DeleteMe(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "请先登录。")
		return
	}
	if err := h.auth.DeleteAccount(c.Request.Context(), caller); err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, gin.H{"deleted": true})
}

func handleAuthError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, service.ErrPendingVerification):
		response.Forbidden(c, response.CodeForbidden, "请先查收验证邮件，确认邮箱后再登录。")
	case errors.Is(err, mailer.ErrDisabled):
		response.ServiceUnavailable(c, "邮件服务未配置，暂时无法发送验证邮件。")
	case errors.Is(err, mailer.ErrLimit):
		response.TooManyRequests(c, "发送次数已达上限。")
	case errors.Is(err, service.ErrInvalidEmail):
		response.BadRequest(c, response.CodeInvalidField, "请输入有效的邮箱地址。")
	case errors.Is(err, service.ErrWeakPassword):
		response.BadRequest(c, response.CodeInvalidField, "密码需为 8–30 个字符，数字、字母、特殊符号至少包含两类。")
	case errors.Is(err, service.ErrInvalidParameter):
		response.BadRequest(c, response.CodeInvalidParam, "请检查填写的内容。")
	case errors.Is(err, service.ErrEmailAlreadyExists):
		response.Conflict(c, "该邮箱已注册，请直接登录。")
	case errors.Is(err, service.ErrInvalidCredentials):
		response.Unauthorized(c, "邮箱或密码不正确。")
	case errors.Is(err, service.ErrInvalidToken), errors.Is(err, service.ErrTokenRevoked):
		response.Unauthorized(c, "登录已失效，请重新登录。")
	case errors.Is(err, service.ErrAccountBlocked):
		response.Forbidden(c, response.CodeForbidden, "账户已被冻结或停用。")
	case errors.Is(err, service.ErrUserNotFound):
		response.NotFound(c, response.CodeNotFound, "找不到该用户。")
	default:
		response.InternalError(c, "服务暂时不可用，请稍后再试。")
	}
}
