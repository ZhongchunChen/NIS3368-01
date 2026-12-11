package handler

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type stubUserStore struct {
	users map[string]*model.User
}

func (s *stubUserStore) CreateUser(ctx context.Context, user *model.User) error {
	if _, ok := s.users[user.Email]; ok {
		return repository.ErrDuplicateEmail
	}
	user.ID = uint64(len(s.users) + 1)
	cp := *user
	s.users[cp.Email] = &cp
	return nil
}

func (s *stubUserStore) GetActiveUserByEmail(ctx context.Context, email string) (*model.User, error) {
	u, ok := s.users[email]
	if !ok {
		return nil, repository.ErrNotFound
	}
	cp := *u
	return &cp, nil
}

func (s *stubUserStore) GetActiveUserByPublicID(ctx context.Context, publicID string) (*model.User, error) {
	for _, u := range s.users {
		if u.PublicID == publicID {
			cp := *u
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func (s *stubUserStore) UpdateLastLogin(ctx context.Context, publicID string, loginAt time.Time, loginIP string) error {
	return nil
}

func TestAuthHandler_RegisterLoginAndSecurity(t *testing.T) {
	gin.SetMode(gin.TestMode)
	loc, _ := time.LoadLocation("Asia/Shanghai")
	store := &stubUserStore{users: make(map[string]*model.User)}
	jwtMgr, _ := service.NewJWTManager("handler-test-secret", "jiaoliu-test", time.Hour)
	authSvc := service.NewAuthService(store, jwtMgr, loc)
	authH := NewAuthHandler(authSvc, 16*1024)

	r := gin.New()
	r.Use(middleware.RequestID())
	r.POST("/api/v1/auth/register", authH.Register)
	r.POST("/api/v1/auth/login", authH.Login)

	postJSON := func(path, body string) *httptest.ResponseRecorder {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		r.ServeHTTP(rec, req)
		return rec
	}

	t.Run("register returns 201 and never exposes internal id or password_hash", func(t *testing.T) {
		rec := postJSON("/api/v1/auth/register", `{"email":"new@example.test","password":"StrongPassword1!","nickname":"New User"}`)
		if rec.Code != http.StatusCreated {
			t.Fatalf("status = %d, want 201 (body=%s)", rec.Code, rec.Body.String())
		}
		raw := rec.Body.String()
		for _, forbidden := range []string{`"password_hash"`, `"passwordHash"`, `"token_version"`, `"tokenVersion"`, `"id":`} {
			if strings.Contains(raw, forbidden) {
				t.Errorf("forbidden internal field %s leaked in response: %s", forbidden, raw)
			}
		}

		// Duplicate registration returns 409 conflict
		recDup := postJSON("/api/v1/auth/register", `{"email":"new@example.test","password":"StrongPassword1!"}`)
		if recDup.Code != http.StatusConflict {
			t.Fatalf("duplicate status = %d, want 409", recDup.Code)
		}
	})

	t.Run("mass-assignment of role/status rejected with 400 invalid_body", func(t *testing.T) {
		rec := postJSON("/api/v1/auth/register", `{"email":"escalate@example.test","password":"StrongPassword1!","role":9}`)
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("status = %d, want 400", rec.Code)
		}
		var env response.ErrorEnvelope
		if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		if env.Error.Code != response.CodeInvalidBody {
			t.Errorf("code = %q, want %q", env.Error.Code, response.CodeInvalidBody)
		}
	})

	t.Run("login returns 200 for active, 401 for wrong password, 403 for blocked", func(t *testing.T) {
		rec := postJSON("/api/v1/auth/login", `{"email":"new@example.test","password":"StrongPassword1!"}`)
		if rec.Code != http.StatusOK {
			t.Fatalf("login status = %d, want 200", rec.Code)
		}

		recBad := postJSON("/api/v1/auth/login", `{"email":"new@example.test","password":"WrongPassword!"}`)
		if recBad.Code != http.StatusUnauthorized {
			t.Fatalf("wrong password status = %d, want 401", recBad.Code)
		}

		store.users["new@example.test"].Status = model.UserStatusBlocked
		recBlocked := postJSON("/api/v1/auth/login", `{"email":"new@example.test","password":"StrongPassword1!"}`)
		if recBlocked.Code != http.StatusForbidden {
			t.Fatalf("blocked status = %d, want 403", recBlocked.Code)
		}
	})
}
