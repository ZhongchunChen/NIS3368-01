package service

import (
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"go.uber.org/zap"
	"go.uber.org/zap/zapcore"
	"go.uber.org/zap/zaptest/observer"
	"golang.org/x/crypto/bcrypt"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

type fakeUserStore struct {
	pending    *model.User
	byEmail    map[string]*model.User
	byPublicID map[string]*model.User
	nextID     uint64
}

func newFakeUserStore() *fakeUserStore {
	return &fakeUserStore{
		byEmail:    make(map[string]*model.User),
		byPublicID: make(map[string]*model.User),
		nextID:     1,
	}
}

func (f *fakeUserStore) StageRegistration(ctx context.Context, email, hash, name string) error {
	f.pending = &model.User{Email: email, PasswordHash: hash, Nickname: name, TokenVersion: 1, Role: 1, Status: 1, AIQuotaTier: 1}
	return nil
}
func (f *fakeUserStore) ConfirmRegistration(ctx context.Context, key, id string) error {
	now := time.Now()
	f.pending.EmailVerifiedAt = &now
	f.pending.PublicID = id
	return f.CreateUser(ctx, f.pending)
}
func (f *fakeUserStore) CreateUser(ctx context.Context, user *model.User) error {
	if _, exists := f.byEmail[user.Email]; exists {
		return repository.ErrDuplicateEmail
	}
	user.ID = f.nextID
	f.nextID++
	cp := *user
	f.byEmail[cp.Email] = &cp
	f.byPublicID[cp.PublicID] = &cp
	return nil
}

func (f *fakeUserStore) GetActiveUserByEmail(ctx context.Context, email string) (*model.User, error) {
	u, ok := f.byEmail[email]
	if !ok || u.DeletedAt.Valid {
		return nil, repository.ErrNotFound
	}
	cp := *u
	return &cp, nil
}

func (f *fakeUserStore) GetActiveUserByPublicID(ctx context.Context, publicID string) (*model.User, error) {
	u, ok := f.byPublicID[publicID]
	if !ok || u.DeletedAt.Valid {
		return nil, repository.ErrNotFound
	}
	cp := *u
	return &cp, nil
}

func (f *fakeUserStore) UpdateLastLogin(ctx context.Context, publicID string, loginAt time.Time, loginIP string) error {
	u, ok := f.byPublicID[publicID]
	if !ok {
		return repository.ErrNotFound
	}
	u.LastLoginAt = &loginAt
	u.LastLoginIP = loginIP
	return nil
}

func (f *fakeUserStore) UpdatePasswordAndBumpVersion(ctx context.Context, publicID, newPasswordHash string) (repository.CachedUserAuthState, error) {
	u, ok := f.byPublicID[publicID]
	if !ok || u.DeletedAt.Valid {
		return repository.CachedUserAuthState{}, repository.ErrNotFound
	}
	u.PasswordHash = newPasswordHash
	u.TokenVersion++
	return repository.CachedUserAuthState{Status: u.Status, TokenVersion: u.TokenVersion, Role: u.Role}, nil
}

func (f *fakeUserStore) SetUserStatusAndBumpVersion(ctx context.Context, publicID string, status uint8) (repository.CachedUserAuthState, error) {
	u, ok := f.byPublicID[publicID]
	if !ok || u.DeletedAt.Valid {
		return repository.CachedUserAuthState{}, repository.ErrNotFound
	}
	u.Status = status
	u.TokenVersion++
	return repository.CachedUserAuthState{Status: u.Status, TokenVersion: u.TokenVersion, Role: u.Role}, nil
}

func (f *fakeUserStore) SoftDeleteAndRewriteEmail(ctx context.Context, publicID string, now time.Time) (uint32, error) {
	u, ok := f.byPublicID[publicID]
	if !ok || u.DeletedAt.Valid {
		return 0, repository.ErrNotFound
	}
	delete(f.byEmail, u.Email)
	u.Email = fmt.Sprintf("del.%d.%s@deleted.invalid", now.Unix(), u.PublicID)
	u.DeletedAt = gorm.DeletedAt{Time: now, Valid: true}
	u.TokenVersion++
	f.byEmail[u.Email] = u
	return u.TokenVersion, nil
}

type fakeAuthStateStore struct {
	blacklist map[string]bool
	userState map[string]repository.CachedUserAuthState
}

func newFakeAuthStateStore() *fakeAuthStateStore {
	return &fakeAuthStateStore{
		blacklist: make(map[string]bool),
		userState: make(map[string]repository.CachedUserAuthState),
	}
}

func (f *fakeAuthStateStore) BlacklistToken(ctx context.Context, jti string, ttl time.Duration) error {
	f.blacklist[jti] = true
	return nil
}

func (f *fakeAuthStateStore) IsTokenBlacklisted(ctx context.Context, jti string) (bool, error) {
	return f.blacklist[jti], nil
}

func (f *fakeAuthStateStore) GetUserAuthState(ctx context.Context, publicID string) (repository.CachedUserAuthState, bool, error) {
	st, ok := f.userState[publicID]
	return st, ok, nil
}

func (f *fakeAuthStateStore) SetUserAuthState(ctx context.Context, publicID string, state repository.CachedUserAuthState, ttl time.Duration) error {
	// Mirror Redis monotonic Lua script: never overwrite a newer token_version with a stale one.
	if cur, ok := f.userState[publicID]; ok && cur.TokenVersion > state.TokenVersion {
		return nil
	}
	f.userState[publicID] = state
	return nil
}

func (f *fakeAuthStateStore) DeleteUserAuthState(ctx context.Context, publicID string) error {
	delete(f.userState, publicID)
	return nil
}

func TestJWTManager_SignVerifyAndAttacks(t *testing.T) {
	mgr, err := NewJWTManager("test-secret-key-at-least-32-chars", "jiaoliu-test", 2*time.Hour)
	if err != nil {
		t.Fatalf("NewJWTManager: %v", err)
	}

	now := time.Date(2026, 12, 11, 18, 0, 0, 0, time.UTC)
	u := &model.User{
		PublicID:     "11111111-1111-4111-8111-111111111111",
		Role:         model.UserRoleStudent,
		TokenVersion: 3,
	}

	token, signedClaims, err := mgr.Sign(u, now)
	if err != nil {
		t.Fatalf("Sign: %v", err)
	}

	claims, err := mgr.Verify(token, now.Add(time.Minute))
	if err != nil {
		t.Fatalf("Verify valid token: %v", err)
	}
	if claims.Sub != u.PublicID || claims.TokenVersion != 3 || claims.Role != 1 || claims.JTI != signedClaims.JTI {
		t.Errorf("unexpected verified claims: %+v", claims)
	}

	if _, err := mgr.Verify(token, now.Add(3*time.Hour)); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("expired token err = %v, want ErrInvalidToken", err)
	}

	parts := strings.Split(token, ".")
	tampered := parts[0] + "." + base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"11111111-1111-4111-8111-111111111111","jti":"x","iss":"jiaoliu-test","exp":9999999999,"tv":3,"role":9}`)) + "." + parts[2]
	if _, err := mgr.Verify(tampered, now); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("tampered token err = %v, want ErrInvalidToken", err)
	}

	algNoneHdr := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"none","typ":"JWT"}`))
	algNoneTok := algNoneHdr + "." + parts[1] + "."
	if _, err := mgr.Verify(algNoneTok, now); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("alg=none token err = %v, want ErrInvalidToken", err)
	}

	otherMgr, _ := NewJWTManager("another-secret-key", "jiaoliu-test", time.Hour)
	if _, err := otherMgr.Verify(token, now); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("wrong secret err = %v, want ErrInvalidToken", err)
	}
}

func TestAuthService_LifecycleRevocationAndAuditLogs(t *testing.T) {
	loc, _ := time.LoadLocation("Asia/Shanghai")
	store := newFakeUserStore()
	state := newFakeAuthStateStore()
	core, logs := observer.New(zapcore.InfoLevel)
	log := zap.New(core)

	mgr, _ := NewJWTManager("test-secret-key", "jiaoliu-test", 2*time.Hour)
	svc := NewAuthService(store, state, mgr, loc, log)
	svc.bcryptCost = bcrypt.MinCost
	ctx := context.Background()

	// 1. Register
	reg, err := registerAndLogin(svc, ctx, RegisterInput{
		Email:    "  Alice@Example.Test ",
		Password: "StrongPassword123!",
		Nickname: "Alice",
		ClientIP: "127.0.0.1",
	})
	if err != nil {
		t.Fatalf("Register: %v", err)
	}
	if reg.User.Email != "alice@example.test" || !strings.HasSuffix(reg.User.LastLoginAt, "+08:00") {
		t.Fatalf("unexpected register user: %+v", reg.User)
	}

	// 2. Authenticate valid token
	caller, err := svc.AuthenticateToken(ctx, reg.AccessToken)
	if err != nil {
		t.Fatalf("AuthenticateToken: %v", err)
	}
	if caller.PublicID != reg.User.PublicID || caller.TokenVersion != 1 {
		t.Errorf("unexpected caller: %+v", caller)
	}

	// 3. Logout revokes jti immediately
	if err := svc.Logout(ctx, caller); err != nil {
		t.Fatalf("Logout: %v", err)
	}
	if _, err := svc.AuthenticateToken(ctx, reg.AccessToken); !errors.Is(err, ErrTokenRevoked) {
		t.Errorf("logged-out token err = %v, want ErrTokenRevoked", err)
	}

	// 4. Login again -> ChangePassword invalidates prior token immediately via token_version bump
	loginRes, err := svc.Login(ctx, LoginInput{
		Email:    "alice@example.test",
		Password: "StrongPassword123!",
		ClientIP: "203.0.113.10",
	})
	if err != nil {
		t.Fatalf("Login: %v", err)
	}
	if err := svc.ChangePassword(ctx, loginRes.User.PublicID, "StrongPassword123!", "NewStrongPassword456!"); err != nil {
		t.Fatalf("ChangePassword: %v", err)
	}
	if _, err := svc.AuthenticateToken(ctx, loginRes.AccessToken); !errors.Is(err, ErrTokenRevoked) {
		t.Errorf("pre-change-password token err = %v, want ErrTokenRevoked", err)
	}

	// 5. Login with new password -> Admin bans user -> token rejected with ErrAccountBlocked
	loginRes2, err := svc.Login(ctx, LoginInput{
		Email:    "alice@example.test",
		Password: "NewStrongPassword456!",
	})
	if err != nil {
		t.Fatalf("Login with new password: %v", err)
	}
	if err := simulateStatusChange(ctx, store, state, loginRes2.User.PublicID, model.UserStatusBlocked); err != nil {
		t.Fatalf("SetUserStatus(blocked): %v", err)
	}
	if _, err := svc.AuthenticateToken(ctx, loginRes2.AccessToken); !errors.Is(err, ErrAccountBlocked) {
		t.Errorf("banned user token err = %v, want ErrAccountBlocked", err)
	}

	// Unban -> login -> Soft-delete & re-register same email
	if err := simulateStatusChange(ctx, store, state, loginRes2.User.PublicID, model.UserStatusActive); err != nil {
		t.Fatalf("SetUserStatus(active): %v", err)
	}
	loginRes3, err := svc.Login(ctx, LoginInput{Email: "alice@example.test", Password: "NewStrongPassword456!"})
	if err != nil {
		t.Fatalf("Login after unban: %v", err)
	}
	caller3, err := svc.AuthenticateToken(ctx, loginRes3.AccessToken)
	if err != nil {
		t.Fatalf("AuthenticateToken after unban: %v", err)
	}
	if err := svc.DeleteAccount(ctx, caller3); err != nil {
		t.Fatalf("DeleteAccount: %v", err)
	}
	if _, err := svc.AuthenticateToken(ctx, loginRes3.AccessToken); err == nil {
		t.Errorf("expected deleted account token to be rejected")
	}
	if err := svc.Register(ctx, RegisterInput{Email: "alice@example.test", Password: "ReRegisteredPassword1!"}); err != nil {
		t.Errorf("expected re-registration of same email after soft-delete to succeed, got %v", err)
	}

	// 6. T-04: Verify audit logs never leak passwords or raw JWTs
	for _, entry := range logs.All() {
		for _, field := range entry.Context {
			if strings.Contains(field.String, "StrongPassword123!") ||
				strings.Contains(field.String, "NewStrongPassword456!") ||
				strings.Contains(field.String, loginRes.AccessToken) {
				t.Fatalf("sensitive credential leaked in audit log field %s: %s", field.Key, field.String)
			}
		}
	}
}

func TestAuthService_StaleCacheFillCannotOverwriteRevocation(t *testing.T) {
	loc, _ := time.LoadLocation("Asia/Shanghai")
	store := newFakeUserStore()
	state := newFakeAuthStateStore()
	mgr, _ := NewJWTManager("test-secret-key", "jiaoliu-test", 2*time.Hour)
	svc := NewAuthService(store, state, mgr, loc, nil)
	svc.bcryptCost = bcrypt.MinCost
	ctx := context.Background()

	reg, err := registerAndLogin(svc, ctx, RegisterInput{Email: "race@example.test", Password: "InitialPassword1!"})
	if err != nil {
		t.Fatalf("Register: %v", err)
	}
	pubID := reg.User.PublicID

	// Password change bumps token_version 1 -> 2 and writes monotonically to Redis.
	if err := svc.ChangePassword(ctx, pubID, "InitialPassword1!", "UpdatedPassword2!"); err != nil {
		t.Fatalf("ChangePassword: %v", err)
	}

	// Simulate a concurrent cache-miss fill trying to write stale version 1 back.
	_ = state.SetUserAuthState(ctx, pubID, repository.CachedUserAuthState{
		Status:       model.UserStatusActive,
		TokenVersion: 1,
		Role:         model.UserRoleStudent,
	}, 5*time.Minute)

	// Old token (tv=1) MUST still be rejected immediately.
	if _, err := svc.AuthenticateToken(ctx, reg.AccessToken); !errors.Is(err, ErrTokenRevoked) {
		t.Fatalf("stale cache fill bypassed password revocation! err = %v, want ErrTokenRevoked", err)
	}

	// Admin ban bumps token_version 2 -> 3 with Status=Blocked.
	login2, err := svc.Login(ctx, LoginInput{Email: "race@example.test", Password: "UpdatedPassword2!"})
	if err != nil {
		t.Fatalf("Login after password change: %v", err)
	}
	if err := simulateStatusChange(ctx, store, state, pubID, model.UserStatusBlocked); err != nil {
		t.Fatalf("SetUserStatus(blocked): %v", err)
	}

	// Simulate a concurrent cache-miss fill trying to write stale active version 2 back.
	_ = state.SetUserAuthState(ctx, pubID, repository.CachedUserAuthState{
		Status:       model.UserStatusActive,
		TokenVersion: 2,
		Role:         model.UserRoleStudent,
	}, 5*time.Minute)

	if _, err := svc.AuthenticateToken(ctx, login2.AccessToken); !errors.Is(err, ErrAccountBlocked) {
		t.Fatalf("stale cache fill bypassed account ban! err = %v, want ErrAccountBlocked", err)
	}
}

// Simulate a change made outside the application by the management service.
func simulateStatusChange(ctx context.Context, store *fakeUserStore, cache *fakeAuthStateStore, id string, status uint8) error {
	next, err := store.SetUserStatusAndBumpVersion(ctx, id, status)
	if err != nil {
		return err
	}
	return cache.SetUserAuthState(ctx, id, next, time.Minute)
}

func registerAndLogin(s *AuthService, ctx context.Context, in RegisterInput) (AuthResultDTO, error) {
	if err := s.Register(ctx, in); err != nil {
		return AuthResultDTO{}, err
	}
	if err := s.ConfirmRegistration(ctx, strings.Repeat("a", 64)); err != nil {
		return AuthResultDTO{}, err
	}
	return s.Login(ctx, LoginInput{Email: in.Email, Password: in.Password, ClientIP: in.ClientIP})
}

func TestToUserProfileDTOEmailChangeCooldown(t *testing.T) {
	loc := time.FixedZone("CST", 8*3600)
	future := time.Now().Add(10 * 24 * time.Hour)
	past := time.Now().Add(-time.Hour)

	dtoFuture := toUserProfileDTO(&model.User{PublicID: "u1", Email: "a@example.test", EmailChangeAvailableAt: &future}, loc)
	if dtoFuture.EmailChangeAvailableAt == "" {
		t.Fatal("expected future emailChangeAvailableAt to be populated")
	}
	dtoPast := toUserProfileDTO(&model.User{PublicID: "u1", Email: "a@example.test", EmailChangeAvailableAt: &past}, loc)
	if dtoPast.EmailChangeAvailableAt != "" {
		t.Fatalf("expected past emailChangeAvailableAt to be omitted, got %q", dtoPast.EmailChangeAvailableAt)
	}
}
