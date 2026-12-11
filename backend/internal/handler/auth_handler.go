package handler

import (
	"errors"
	"regexp"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

var uuidPattern = regexp.MustCompile(`^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`)

// AuthHandler serves account registration, login, logout, profile, quota,
// password change, soft-deletion, and admin status controls.
type AuthHandler struct {
	auth             *service.AuthService
	quotas           *service.QuotaService
	maxJSONBodyBytes int64
}

func NewAuthHandler(auth *service.AuthService, maxJSONBodyBytes int64) *AuthHandler {
	return &AuthHandler{
		auth:             auth,
		maxJSONBodyBytes: maxJSONBodyBytes,
	}
}

// WithQuotaService attaches an optional QuotaService for GET /api/v1/users/me/quota.
func (h *AuthHandler) WithQuotaService(quotas *service.QuotaService) *AuthHandler {
	h.quotas = quotas
	return h
}

type registerRequest struct {
	Email    *string `json:"email"`
	Password *string `json:"password"`
	Nickname *string `json:"nickname"`
}

type loginRequest struct {
	Email    *string `json:"email"`
	Password *string `json:"password"`
}

type changePasswordRequest struct {
	CurrentPassword *string `json:"currentPassword"`
	NewPassword     *string `json:"newPassword"`
}

type adminUserStatusRequest struct {
	Status *uint8 `json:"status"`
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
		response.BadRequest(c, response.CodeInvalidField, "email and password are required")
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

	res, err := h.auth.Register(c.Request.Context(), service.RegisterInput{
		Email:    *req.Email,
		Password: *req.Password,
		Nickname: nickname,
		ClientIP: c.ClientIP(),
	})
	if err != nil {
		handleAuthError(c, err)
		return
	}
	response.Created(c, res)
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
		response.BadRequest(c, response.CodeInvalidField, "email and password are required")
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
		response.Unauthorized(c, "authentication required")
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
		response.Unauthorized(c, "authentication required")
		return
	}

	var req changePasswordRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}
	if req.CurrentPassword == nil || req.NewPassword == nil {
		response.BadRequest(c, response.CodeInvalidField, "currentPassword and newPassword are required")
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
		response.Unauthorized(c, "authentication required")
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
		response.Unauthorized(c, "authentication required")
		return
	}
	if h.quotas == nil {
		response.ServiceUnavailable(c, "quota service unavailable")
		return
	}
	profile, err := h.auth.GetProfile(c.Request.Context(), caller.PublicID)
	if err != nil {
		handleAuthError(c, err)
		return
	}
	status, err := h.quotas.Status(c.Request.Context(), caller.PublicID, profile.AIQuotaTier)
	if err != nil {
		response.ServiceUnavailable(c, "quota service unavailable")
		return
	}
	response.OK(c, status)
}

// GetUser serves GET /api/v1/users/:public_id (protected by RequireSelfOrRole).
func (h *AuthHandler) GetUser(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	targetID := c.Param("public_id")
	if !uuidPattern.MatchString(targetID) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid user public_id")
		return
	}
	profile, err := h.auth.GetProfile(c.Request.Context(), targetID)
	if err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, profile)
}

// DeleteMe serves DELETE /api/v1/users/me (soft-deletes and rewrites email).
func (h *AuthHandler) DeleteMe(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "authentication required")
		return
	}
	if err := h.auth.DeleteAccount(c.Request.Context(), caller); err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, gin.H{"deleted": true})
}

// AdminUpdateUserStatus serves POST /api/v1/admin/users/:public_id/status.
func (h *AuthHandler) AdminUpdateUserStatus(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	caller, ok := middleware.GetAuthUser(c)
	if !ok {
		response.Unauthorized(c, "authentication required")
		return
	}
	targetID := c.Param("public_id")
	if !uuidPattern.MatchString(targetID) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid user public_id")
		return
	}

	var req adminUserStatusRequest
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}
	if req.Status == nil {
		response.BadRequest(c, response.CodeInvalidField, "status is required")
		return
	}

	if err := h.auth.SetUserStatus(c.Request.Context(), caller.PublicID, targetID, *req.Status); err != nil {
		handleAuthError(c, err)
		return
	}
	response.OK(c, gin.H{"publicId": targetID, "status": *req.Status})
}

func handleAuthError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, service.ErrInvalidEmail):
		response.BadRequest(c, response.CodeInvalidField, "invalid email address")
	case errors.Is(err, service.ErrWeakPassword):
		response.BadRequest(c, response.CodeInvalidField, "password must be between 8 and 72 characters")
	case errors.Is(err, service.ErrInvalidParameter):
		response.BadRequest(c, response.CodeInvalidParam, "invalid parameter")
	case errors.Is(err, service.ErrEmailAlreadyExists):
		response.Conflict(c, "email is already registered")
	case errors.Is(err, service.ErrInvalidCredentials), errors.Is(err, service.ErrInvalidToken), errors.Is(err, service.ErrTokenRevoked):
		response.Unauthorized(c, "invalid email, password, or token")
	case errors.Is(err, service.ErrAccountBlocked):
		response.Forbidden(c, response.CodeForbidden, "account is frozen or blocked")
	case errors.Is(err, service.ErrUserNotFound):
		response.NotFound(c, response.CodeNotFound, "user not found")
	default:
		response.InternalError(c, "internal server error")
	}
}
