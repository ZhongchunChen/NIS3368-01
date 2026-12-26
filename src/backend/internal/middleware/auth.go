package middleware

import (
	"context"
	"errors"
	"strings"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

const authUserContextKey = "auth_user"

// TokenAuthenticator verifies a bearer JWT and returns the active caller identity.
type TokenAuthenticator interface {
	AuthenticateToken(ctx context.Context, rawToken string) (service.AuthenticatedUser, error)
}

// Authenticate validates Authorization: Bearer <token>, checks Redis jti blacklist
// and current (status, token_version), and stores AuthenticatedUser in context.
func Authenticate(authenticator TokenAuthenticator) gin.HandlerFunc {
	return authenticate(authenticator, false)
}

func authenticate(authenticator TokenAuthenticator, optional bool) gin.HandlerFunc {
	return func(c *gin.Context) {
		rawHeader := strings.TrimSpace(c.GetHeader("Authorization"))
		if optional && (authenticator == nil || rawHeader == "") {
			c.Next()
			return
		}
		if rawHeader == "" {
			response.Unauthorized(c, "missing authorization token")
			c.Abort()
			return
		}

		parts := strings.SplitN(rawHeader, " ", 2)
		if len(parts) != 2 || !strings.EqualFold(parts[0], "Bearer") || strings.TrimSpace(parts[1]) == "" {
			response.Unauthorized(c, "invalid authorization header")
			c.Abort()
			return
		}

		user, err := authenticator.AuthenticateToken(c.Request.Context(), strings.TrimSpace(parts[1]))
		if err != nil {
			switch {
			case errors.Is(err, service.ErrAccountBlocked):
				response.Forbidden(c, response.CodeForbidden, "account is frozen or blocked")
			case errors.Is(err, service.ErrInvalidToken), errors.Is(err, service.ErrTokenRevoked):
				response.Unauthorized(c, "invalid or revoked token")
			default:
				response.ServiceUnavailable(c, "authentication service unavailable")
			}
			c.Abort()
			return
		}

		if !optional || user.EmailVerified {
			c.Set(authUserContextKey, user)
		}
		c.Next()
	}
}

// OptionalAuthenticate validates supplied tokens but gives unverified users
// the same IP quota and guest session as requests without a token.
func OptionalAuthenticate(authenticator TokenAuthenticator) gin.HandlerFunc {
	return authenticate(authenticator, true)
}

func RequireVerifiedEmail(c *gin.Context) {
	u, ok := GetAuthUser(c)
	if !ok || !u.EmailVerified {
		response.Forbidden(c, response.CodeForbidden, "请先验证邮箱。")
		c.Abort()
		return
	}
	c.Next()
}

// GetAuthUser retrieves the authenticated caller from Gin context.
func GetAuthUser(c *gin.Context) (service.AuthenticatedUser, bool) {
	if c == nil {
		return service.AuthenticatedUser{}, false
	}
	v, ok := c.Get(authUserContextKey)
	if !ok {
		return service.AuthenticatedUser{}, false
	}
	u, ok := v.(service.AuthenticatedUser)
	return u, ok
}

// RequireRole enforces vertical role-based access control (docs/frontend/security.md T-08).
func RequireRole(allowedRoles ...uint8) gin.HandlerFunc {
	allowed := make(map[uint8]struct{}, len(allowedRoles))
	for _, r := range allowedRoles {
		allowed[r] = struct{}{}
	}

	return func(c *gin.Context) {
		user, ok := GetAuthUser(c)
		if !ok {
			response.Unauthorized(c, "authentication required")
			c.Abort()
			return
		}
		if _, permitted := allowed[user.Role]; !permitted {
			response.Forbidden(c, response.CodeForbidden, "insufficient permissions")
			c.Abort()
			return
		}
		c.Next()
	}
}

// RequireSelfOrRole enforces object-level authorization preventing horizontal
// privilege escalation (docs/frontend/security.md SR-05 / T-08).
func RequireSelfOrRole(paramName string, privilegedRoles ...uint8) gin.HandlerFunc {
	privileged := make(map[uint8]struct{}, len(privilegedRoles))
	for _, r := range privilegedRoles {
		privileged[r] = struct{}{}
	}

	return func(c *gin.Context) {
		user, ok := GetAuthUser(c)
		if !ok {
			response.Unauthorized(c, "authentication required")
			c.Abort()
			return
		}
		if c.Param(paramName) == user.PublicID {
			c.Next()
			return
		}
		if _, ok := privileged[user.Role]; ok {
			c.Next()
			return
		}
		response.Forbidden(c, response.CodeForbidden, "access to target user resource is forbidden")
		c.Abort()
	}
}
