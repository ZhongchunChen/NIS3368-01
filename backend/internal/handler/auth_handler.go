package handler

import (
	"errors"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

// AuthHandler serves account registration and login routes.
type AuthHandler struct {
	auth             *service.AuthService
	maxJSONBodyBytes int64
}

func NewAuthHandler(auth *service.AuthService, maxJSONBodyBytes int64) *AuthHandler {
	return &AuthHandler{
		auth:             auth,
		maxJSONBodyBytes: maxJSONBodyBytes,
	}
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

func handleAuthError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, service.ErrInvalidEmail):
		response.BadRequest(c, response.CodeInvalidField, "invalid email address")
	case errors.Is(err, service.ErrWeakPassword):
		response.BadRequest(c, response.CodeInvalidField, "password must be between 8 and 72 characters")
	case errors.Is(err, service.ErrEmailAlreadyExists):
		response.Conflict(c, "email is already registered")
	case errors.Is(err, service.ErrInvalidCredentials):
		response.Unauthorized(c, "invalid email or password")
	case errors.Is(err, service.ErrAccountBlocked):
		response.Forbidden(c, response.CodeForbidden, "account is frozen or blocked")
	default:
		response.InternalError(c, "internal server error")
	}
}
