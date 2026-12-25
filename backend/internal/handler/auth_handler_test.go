package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type stubUserStore struct {
	pending *model.User
	users   map[string]*model.User
}

func (f *stubUserStore) StageRegistration(ctx context.Context, email, hash, name string) error {
	f.pending = &model.User{Email: email, PasswordHash: hash, Nickname: name, TokenVersion: 1, Role: 1, Status: 1, AIQuotaTier: 1}
	return nil
}
func (f *stubUserStore) ConfirmRegistration(ctx context.Context, key, id string) error {
	now := time.Now()
	f.pending.EmailVerifiedAt = &now
	f.pending.PublicID = id
	return f.CreateUser(ctx, f.pending)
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
	if !ok || u.DeletedAt.Valid {
		return nil, repository.ErrNotFound
	}
	cp := *u
	return &cp, nil
}

func (s *stubUserStore) GetActiveUserByPublicID(ctx context.Context, publicID string) (*model.User, error) {
	for _, u := range s.users {
		if u.PublicID == publicID && !u.DeletedAt.Valid {
			cp := *u
			return &cp, nil
		}
	}
	return nil, repository.ErrNotFound
}

func (s *stubUserStore) UpdateLastLogin(ctx context.Context, publicID string, loginAt time.Time, loginIP string) error {
	return nil
}

func (s *stubUserStore) UpdatePasswordAndBumpVersion(ctx context.Context, publicID, newPasswordHash string) (repository.CachedUserAuthState, error) {
	for _, u := range s.users {
		if u.PublicID == publicID && !u.DeletedAt.Valid {
			u.PasswordHash = newPasswordHash
			u.TokenVersion++
			return repository.CachedUserAuthState{Status: u.Status, TokenVersion: u.TokenVersion, Role: u.Role}, nil
		}
	}
	return repository.CachedUserAuthState{}, repository.ErrNotFound
}

func (s *stubUserStore) SoftDeleteAndRewriteEmail(ctx context.Context, publicID string, now time.Time) (uint32, error) {
	for email, u := range s.users {
		if u.PublicID == publicID && !u.DeletedAt.Valid {
			delete(s.users, email)
			u.Email = fmt.Sprintf("del.%d.%s@deleted.invalid", now.Unix(), u.PublicID)
			u.DeletedAt = gorm.DeletedAt{Time: now, Valid: true}
			u.TokenVersion++
			s.users[u.Email] = u
			return u.TokenVersion, nil
		}
	}
	return 0, repository.ErrNotFound
}

func (s *stubUserStore) SetNickname(_ context.Context, id string, version uint32, nickname string) error {
	for _, u := range s.users {
		if u.PublicID == id && u.TokenVersion == version {
			u.Nickname = nickname
			return nil
		}
	}
	return gorm.ErrRecordNotFound
}

func (s *stubUserStore) ChangeEmail(_ context.Context, id string, version uint32, email, binding string) error {
	for _, u := range s.users {
		if u.PublicID == id && u.TokenVersion == version {
			return nil
		}
	}
	return gorm.ErrRecordNotFound
}

type stubAuthStateStore struct {
	blacklist map[string]bool
	userState map[string]repository.CachedUserAuthState
}

func (s *stubAuthStateStore) BlacklistToken(ctx context.Context, jti string, ttl time.Duration) error {
	s.blacklist[jti] = true
	return nil
}

func (s *stubAuthStateStore) IsTokenBlacklisted(ctx context.Context, jti string) (bool, error) {
	return s.blacklist[jti], nil
}

func (s *stubAuthStateStore) GetUserAuthState(ctx context.Context, publicID string) (repository.CachedUserAuthState, bool, error) {
	st, ok := s.userState[publicID]
	return st, ok, nil
}

func (s *stubAuthStateStore) SetUserAuthState(ctx context.Context, publicID string, state repository.CachedUserAuthState, ttl time.Duration) error {
	s.userState[publicID] = state
	return nil
}

func (s *stubAuthStateStore) DeleteUserAuthState(ctx context.Context, publicID string) error {
	delete(s.userState, publicID)
	return nil
}

func TestAuthHandler_RegisterLoginLogoutAndRBAC(t *testing.T) {
	gin.SetMode(gin.TestMode)
	loc, _ := time.LoadLocation("Asia/Shanghai")
	store := &stubUserStore{users: make(map[string]*model.User)}
	state := &stubAuthStateStore{
		blacklist: make(map[string]bool),
		userState: make(map[string]repository.CachedUserAuthState),
	}
	jwtMgr, _ := service.NewJWTManager("handler-test-secret", "jiaoliu-test", time.Hour)
	authSvc := service.NewAuthService(store, state, jwtMgr, loc, nil)
	authH := NewAuthHandler(authSvc, 16*1024)
	authH.captcha = captchaVerifier{"public", "secret", &http.Client{Transport: testTransport(func(req *http.Request) (*http.Response, error) {
		if req.FormValue("secret") != "secret" {
			t.Fatal("missing secret")
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(`{"success":true,"hostname":"example.com"}`))}, nil
	})}}

	r := gin.New()
	r.Use(middleware.RequestID())
	r.POST("/api/v1/auth/register", authH.Register)
	r.POST("/api/v1/auth/login", authH.Login)

	requireAuth := middleware.Authenticate(authSvc)
	r.POST("/api/v1/auth/logout", requireAuth, authH.Logout)
	r.POST("/api/v1/auth/change-password", requireAuth, authH.ChangePassword)
	r.GET("/api/v1/users/me", requireAuth, authH.Me)
	r.POST("/api/v1/users/me/nickname", requireAuth, middleware.RequireVerifiedEmail, authH.Nickname)
	r.POST("/api/v1/users/me/email", requireAuth, authH.ChangeEmail)
	r.DELETE("/api/v1/users/me", requireAuth, authH.DeleteMe)

	doReq := func(method, path, body, token string) *httptest.ResponseRecorder {
		rec := httptest.NewRecorder()
		if path == "/api/v1/auth/register" || path == "/api/v1/auth/login" {
			body = strings.Replace(body, "{", `{"captcha":"valid",`, 1)
		}
		req := httptest.NewRequest(method, path, strings.NewReader(body))
		if body != "" {
			req.Header.Set("Content-Type", "application/json")
		}
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		r.ServeHTTP(rec, req)
		return rec
	}

	// Register user A & user B
	recA := doReq(http.MethodPost, "/api/v1/auth/register", `{"email":"a@example.test","password":"StrongPassword1!"}`, "")
	if recA.Code != http.StatusOK || len(store.users) != 0 || strings.Contains(recA.Body.String(), "accessToken") {
		t.Fatalf("register A status = %d, want pending", recA.Code)
	}
	if strings.Contains(recA.Body.String(), `"password_hash"`) || strings.Contains(recA.Body.String(), `"id":`) {
		t.Fatalf("internal fields leaked in register response: %s", recA.Body.String())
	}
	if err := authSvc.ConfirmRegistration(context.Background(), strings.Repeat("a", 64)); err != nil {
		t.Fatal(err)
	}
	recA = doReq(http.MethodPost, "/api/v1/auth/login", `{"email":"a@example.test","password":"StrongPassword1!"}`, "")
	var authA struct {
		Data service.AuthResultDTO `json:"data"`
	}
	_ = json.Unmarshal(recA.Body.Bytes(), &authA)

	recB := doReq(http.MethodPost, "/api/v1/auth/register", `{"email":"b@example.test","password":"StrongPassword1!","nickname":"User B"}`, "")
	if err := authSvc.ConfirmRegistration(context.Background(), strings.Repeat("a", 64)); err != nil {
		t.Fatal(err)
	}
	recB = doReq(http.MethodPost, "/api/v1/auth/login", `{"email":"b@example.test","password":"StrongPassword1!"}`, "")
	var authB struct {
		Data service.AuthResultDTO `json:"data"`
	}
	_ = json.Unmarshal(recB.Body.Bytes(), &authB)

	// Mass assignment rejected
	recEsc := doReq(http.MethodPost, "/api/v1/auth/register", `{"email":"c@example.test","password":"StrongPassword1!","role":9}`, "")
	if recEsc.Code != http.StatusBadRequest {
		t.Fatalf("mass assignment status = %d, want 400", recEsc.Code)
	}
	var env response.ErrorEnvelope
	_ = json.Unmarshal(recEsc.Body.Bytes(), &env)
	if env.Error.Code != response.CodeInvalidBody {
		t.Errorf("code = %q, want %q", env.Error.Code, response.CodeInvalidBody)
	}

	// /users/me succeeds for A; horizontal access to B returns 404; vertical access to admin returns 404
	if got := doReq(http.MethodGet, "/api/v1/users/me", "", authA.Data.AccessToken).Code; got != http.StatusOK {
		t.Errorf("/users/me status = %d, want 200", got)
	}
	if got := doReq(http.MethodGet, "/api/v1/users/"+authB.Data.User.PublicID, "", authA.Data.AccessToken).Code; got != http.StatusNotFound {
		t.Errorf("horizontal access status = %d, want 404", got)
	}
	if got := doReq(http.MethodPost, "/api/v1/admin/users/"+authB.Data.User.PublicID+"/status", `{"status":2}`, authA.Data.AccessToken).Code; got != http.StatusNotFound {
		t.Errorf("vertical escalation status = %d, want 404", got)
	}

	for _, tc := range []struct {
		path, body string
		status     int
	}{
		{"nickname", `{"nickname":"a\nb"}`, 400},
		{"nickname", `{"nickname":"` + strings.Repeat("甲", 65) + `"}`, 400},
		{"nickname", `{"nickname":"甲","role":9}`, 400},
		{"nickname", `{"nickname":"甲"}`, 200},
		{"email", `{"email":"b@example.test","currentPassword":"wrong"}`, 403},
		{"email", `{"email":"A@example.test","currentPassword":"StrongPassword1!"}`, 400},
	} {
		rec := doReq(http.MethodPost, "/api/v1/users/me/"+tc.path, tc.body, authA.Data.AccessToken)
		if rec.Code != tc.status {
			t.Fatalf("%s status = %d, want %d", tc.path, rec.Code, tc.status)
		}
	}
	if store.users["a@example.test"].Nickname != "甲" {
		t.Fatal("nickname did not persist")
	}
	// Logout invalidates token A immediately
	if got := doReq(http.MethodPost, "/api/v1/auth/logout", "", authA.Data.AccessToken).Code; got != http.StatusOK {
		t.Fatalf("logout status = %d, want 200", got)
	}
	if got := doReq(http.MethodGet, "/api/v1/users/me", "", authA.Data.AccessToken).Code; got != http.StatusUnauthorized {
		t.Errorf("post-logout /users/me status = %d, want 401", got)
	}

	login := doReq(http.MethodPost, "/api/v1/auth/login", `{"email":"a@example.test","password":"StrongPassword1!"}`, "")
	if err := json.Unmarshal(login.Body.Bytes(), &authA); err != nil {
		t.Fatal(err)
	}
	if got := doReq(http.MethodPost, "/api/v1/users/me/email", `{"email":"next@example.test","currentPassword":"StrongPassword1!"}`, authA.Data.AccessToken).Code; got != http.StatusOK {
		t.Fatalf("change email status = %d", got)
	}
	if got := doReq(http.MethodGet, "/api/v1/users/me", "", authA.Data.AccessToken).Code; got != http.StatusOK {
		t.Fatal("requesting email change revoked active session")
	}

	// Change password invalidates token B immediately
	if got := doReq(http.MethodPost, "/api/v1/auth/change-password", `{"currentPassword":"StrongPassword1!","newPassword":"UpdatedPassword2!"}`, authB.Data.AccessToken).Code; got != http.StatusOK {
		t.Fatalf("change-password status = %d, want 200", got)
	}
	if got := doReq(http.MethodGet, "/api/v1/users/me", "", authB.Data.AccessToken).Code; got != http.StatusUnauthorized {
		t.Errorf("post-change-password /users/me status = %d, want 401", got)
	}
}

type testTransport func(*http.Request) (*http.Response, error)

func (f testTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestCaptchaEnforcement(t *testing.T) {
	h := NewAuthHandler(nil, 16384)
	h.captcha = captchaVerifier{site: "visible", secret: "private", client: &http.Client{Transport: testTransport(func(req *http.Request) (*http.Response, error) {
		reply := `{"success":false}`
		if req.FormValue("response") == "wrong-host" {
			reply = `{"success":true,"hostname":"other.test"}`
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(reply))}, nil
	})}}
	r := gin.New()
	r.POST("/login", h.Login)
	r.POST("/register", h.Register)
	r.POST("/forgot", h.ResetRequest)
	r.GET("/config", h.CaptchaConfig)
	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, httptest.NewRequest("GET", "/config", nil))
	if strings.Contains(rec.Body.String(), "private") || !strings.Contains(rec.Body.String(), "visible") {
		t.Fatal("unexpected public config")
	}
	for _, path := range []string{"/register", "/login", "/forgot"} {
		for token, want := range map[string]int{"": 400, "failed": 403, "wrong-host": 403} {
			rec := httptest.NewRecorder()
			body := fmt.Sprintf(`{"email":"a@example.test","password":"testpass","captcha":%q}`, token)
			if path == "/forgot" {
				body = strings.Replace(body, `"password":"testpass",`, "", 1)
			}
			req := httptest.NewRequest("POST", path, strings.NewReader(body))
			req.Header.Set("Content-Type", "application/json")
			r.ServeHTTP(rec, req)
			if rec.Code != want {
				t.Errorf("%s %s got %d", path, token, rec.Code)
			}
		}
	}
}
