package service

import (
	"context"
	"encoding/base64"
	"errors"
	"strings"
	"testing"
	"time"

	"golang.org/x/crypto/bcrypt"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

type fakeUserStore struct {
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

	// Expired token rejected
	if _, err := mgr.Verify(token, now.Add(3*time.Hour)); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("expired token err = %v, want ErrInvalidToken", err)
	}

	// Tampered payload rejected
	parts := strings.Split(token, ".")
	tampered := parts[0] + "." + base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"11111111-1111-4111-8111-111111111111","jti":"x","iss":"jiaoliu-test","exp":9999999999,"tv":3,"role":9}`)) + "." + parts[2]
	if _, err := mgr.Verify(tampered, now); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("tampered token err = %v, want ErrInvalidToken", err)
	}

	// alg: none attack rejected
	algNoneHdr := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"none","typ":"JWT"}`))
	algNoneTok := algNoneHdr + "." + parts[1] + "."
	if _, err := mgr.Verify(algNoneTok, now); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("alg=none token err = %v, want ErrInvalidToken", err)
	}

	// Wrong secret rejected
	otherMgr, _ := NewJWTManager("another-secret-key", "jiaoliu-test", time.Hour)
	if _, err := otherMgr.Verify(token, now); !errors.Is(err, ErrInvalidToken) {
		t.Errorf("wrong secret err = %v, want ErrInvalidToken", err)
	}
}

func TestAuthService_RegisterAndLogin(t *testing.T) {
	loc, _ := time.LoadLocation("Asia/Shanghai")
	store := newFakeUserStore()
	mgr, _ := NewJWTManager("test-secret-key", "jiaoliu-test", 2*time.Hour)
	svc := NewAuthService(store, mgr, loc)
	svc.bcryptCost = bcrypt.MinCost
	ctx := context.Background()

	t.Run("register creates hashed user with UUIDv4 publicId and rejects duplicates", func(t *testing.T) {
		res, err := svc.Register(ctx, RegisterInput{
			Email:    "  Alice@Example.Test ",
			Password: "StrongPassword123!",
			Nickname: "Alice",
			ClientIP: "127.0.0.1",
		})
		if err != nil {
			t.Fatalf("Register: %v", err)
		}
		if res.TokenType != "Bearer" || res.AccessToken == "" || len(res.User.PublicID) != 36 {
			t.Fatalf("unexpected register response: %+v", res)
		}
		if res.User.Email != "alice@example.test" || res.User.Role != model.UserRoleStudent || res.User.Status != model.UserStatusActive {
			t.Errorf("unexpected user fields: %+v", res.User)
		}
		if !strings.HasSuffix(res.User.LastLoginAt, "+08:00") {
			t.Errorf("expected +08:00 timestamp, got %q", res.User.LastLoginAt)
		}

		if _, err := svc.Register(ctx, RegisterInput{
			Email:    "alice@example.test",
			Password: "AnotherPassword123!",
		}); !errors.Is(err, ErrEmailAlreadyExists) {
			t.Errorf("duplicate register err = %v, want ErrEmailAlreadyExists", err)
		}
	})

	t.Run("validation rejects invalid email and weak/oversized passwords", func(t *testing.T) {
		if _, err := svc.Register(ctx, RegisterInput{Email: "not-an-email", Password: "StrongPassword123!"}); !errors.Is(err, ErrInvalidEmail) {
			t.Errorf("invalid email err = %v, want ErrInvalidEmail", err)
		}
		if _, err := svc.Register(ctx, RegisterInput{Email: "short@example.test", Password: "short"}); !errors.Is(err, ErrWeakPassword) {
			t.Errorf("short password err = %v, want ErrWeakPassword", err)
		}
		if _, err := svc.Register(ctx, RegisterInput{Email: "long@example.test", Password: strings.Repeat("a", 73)}); !errors.Is(err, ErrWeakPassword) {
			t.Errorf("73-byte password err = %v, want ErrWeakPassword", err)
		}
	})

	t.Run("login verifies password, updates IP, and rejects wrong password or blocked user", func(t *testing.T) {
		res, err := svc.Login(ctx, LoginInput{
			Email:    "ALICE@EXAMPLE.TEST",
			Password: "StrongPassword123!",
			ClientIP: "203.0.113.10",
		})
		if err != nil {
			t.Fatalf("Login: %v", err)
		}
		claims, err := mgr.Verify(res.AccessToken, time.Now())
		if err != nil || claims.Sub != res.User.PublicID || claims.TokenVersion != 1 {
			t.Errorf("invalid login JWT claims: %+v (err=%v)", claims, err)
		}
		if store.byEmail["alice@example.test"].LastLoginIP != "203.0.113.10" {
			t.Errorf("last_login_ip not updated")
		}

		if _, err := svc.Login(ctx, LoginInput{Email: "alice@example.test", Password: "WrongPassword!"}); !errors.Is(err, ErrInvalidCredentials) {
			t.Errorf("wrong password err = %v, want ErrInvalidCredentials", err)
		}

		// Block user and verify login is rejected with ErrAccountBlocked
		store.byEmail["alice@example.test"].Status = model.UserStatusBlocked
		if _, err := svc.Login(ctx, LoginInput{Email: "alice@example.test", Password: "StrongPassword123!"}); !errors.Is(err, ErrAccountBlocked) {
			t.Errorf("blocked user err = %v, want ErrAccountBlocked", err)
		}
	})
}
