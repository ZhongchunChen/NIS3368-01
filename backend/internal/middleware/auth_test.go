package middleware

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type stubAuthenticator struct {
	users map[string]service.AuthenticatedUser
	errs  map[string]error
}

func (s *stubAuthenticator) AuthenticateToken(ctx context.Context, rawToken string) (service.AuthenticatedUser, error) {
	if err, ok := s.errs[rawToken]; ok {
		return service.AuthenticatedUser{}, err
	}
	if u, ok := s.users[rawToken]; ok {
		return u, nil
	}
	return service.AuthenticatedUser{}, service.ErrInvalidToken
}

func TestAuthAndRBACMiddleware(t *testing.T) {
	gin.SetMode(gin.TestMode)

	auth := &stubAuthenticator{
		users: map[string]service.AuthenticatedUser{
			"student-token": {PublicID: "11111111-1111-4111-8111-111111111111", JTI: "j1", Role: model.UserRoleStudent, TokenVersion: 1, ExpiresAt: time.Now().Add(time.Hour)},
			"admin-token":   {PublicID: "99999999-9999-4999-8999-999999999999", JTI: "j9", Role: model.UserRoleAdmin, TokenVersion: 1, ExpiresAt: time.Now().Add(time.Hour)},
		},
		errs: map[string]error{
			"revoked-token": service.ErrTokenRevoked,
			"blocked-token": service.ErrAccountBlocked,
		},
	}

	r := gin.New()
	r.Use(RequestID())
	r.GET("/me", Authenticate(auth), func(c *gin.Context) {
		u, _ := GetAuthUser(c)
		response.OK(c, gin.H{"publicId": u.PublicID})
	})
	r.GET("/users/:public_id", Authenticate(auth), RequireSelfOrRole("public_id", model.UserRoleAdmin), func(c *gin.Context) {
		response.OK(c, gin.H{"target": c.Param("public_id")})
	})
	r.POST("/admin/ban", Authenticate(auth), RequireRole(model.UserRoleAdmin), func(c *gin.Context) {
		response.OK(c, gin.H{"ok": true})
	})

	call := func(method, path, token string) int {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(method, path, nil)
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		r.ServeHTTP(rec, req)
		return rec.Code
	}

	if got := call(http.MethodGet, "/me", ""); got != http.StatusUnauthorized {
		t.Errorf("missing token status = %d, want 401", got)
	}
	if got := call(http.MethodGet, "/me", "revoked-token"); got != http.StatusUnauthorized {
		t.Errorf("revoked token status = %d, want 401", got)
	}
	if got := call(http.MethodGet, "/me", "blocked-token"); got != http.StatusForbidden {
		t.Errorf("blocked token status = %d, want 403", got)
	}
	if got := call(http.MethodGet, "/me", "student-token"); got != http.StatusOK {
		t.Errorf("valid token status = %d, want 200", got)
	}

	// Horizontal escalation (SR-05 / T-08): student accessing another user -> 403
	if got := call(http.MethodGet, "/users/22222222-2222-4222-8222-222222222222", "student-token"); got != http.StatusForbidden {
		t.Errorf("horizontal access status = %d, want 403", got)
	}
	// Self access -> 200
	if got := call(http.MethodGet, "/users/11111111-1111-4111-8111-111111111111", "student-token"); got != http.StatusOK {
		t.Errorf("self access status = %d, want 200", got)
	}
	// Admin accessing another user -> 200
	if got := call(http.MethodGet, "/users/22222222-2222-4222-8222-222222222222", "admin-token"); got != http.StatusOK {
		t.Errorf("admin user access status = %d, want 200", got)
	}

	// Vertical escalation (T-08): student calling admin route -> 403; admin -> 200
	if got := call(http.MethodPost, "/admin/ban", "student-token"); got != http.StatusForbidden {
		t.Errorf("vertical escalation status = %d, want 403", got)
	}
	if got := call(http.MethodPost, "/admin/ban", "admin-token"); got != http.StatusOK {
		t.Errorf("admin action status = %d, want 200", got)
	}
}

func TestUnverifiedSessionUsesGuestPermissions(t *testing.T) {
	auth := &stubAuthenticator{users: map[string]service.AuthenticatedUser{"pending": {PublicID: "u"}, "verified": {PublicID: "u", EmailVerified: true}}}
	r := gin.New()
	r.GET("/usage", OptionalAuthenticate(auth), func(c *gin.Context) {
		if _, ok := GetAuthUser(c); ok {
			c.Status(200)
		} else {
			c.Status(204)
		}
	})
	r.GET("/feedback", Authenticate(auth), RequireVerifiedEmail, func(c *gin.Context) { c.Status(200) })
	for _, tc := range []struct {
		path, token string
		want        int
	}{
		{"/usage", "", 204}, {"/usage", "pending", 204}, {"/usage", "verified", 200}, {"/usage", "invalid", 401},
		{"/feedback", "pending", 403}, {"/feedback", "verified", 200},
	} {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, tc.path, nil)
		if tc.token != "" {
			req.Header.Set("Authorization", "Bearer "+tc.token)
		}
		r.ServeHTTP(rec, req)
		if rec.Code != tc.want {
			t.Errorf("%s %s got %d", tc.path, tc.token, rec.Code)
		}
	}
}
