package service

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"golang.org/x/crypto/bcrypt"
)

func TestProfileChanges(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires disposable MySQL")
	}
	db := private.DB("TEST_APP_DSN")
	repo := repository.NewUserRepository(db)
	cache := newFakeAuthStateStore()
	svc := NewAuthService(repo, cache, nil, nil, nil)
	ctx := context.Background()
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	hash, err := bcrypt.GenerateFromPassword([]byte("password"), bcrypt.MinCost)
	check(err)
	address := func() string { return mailer.Random(10) + "@example.test" }
	now := time.Now()
	u := model.User{PublicID: mailer.Random(16), Email: address(), PasswordHash: string(hash), IsEduVerified: true, AIQuotaTier: 2, EmailVerifiedAt: &now}
	check(repo.CreateUser(ctx, &u))
	taken := address()
	check(repo.CreateUser(ctx, &model.User{PublicID: mailer.Random(16), Email: taken, PasswordHash: string(hash)}))
	token := mailer.Random(32)
	check(db.Exec("INSERT INTO account_action_tokens(token_digest,user_id,purpose,email_snapshot,expires_at) VALUES(?,?,?,?,NOW()+INTERVAL 1 HOUR)", mailer.Digest(token), u.ID, mailer.Reset, u.Email).Error)
	caller := AuthenticatedUser{PublicID: u.PublicID, TokenVersion: 1}
	check(svc.SetNickname(ctx, caller, "甲"))
	if !errors.Is(svc.ChangeEmail(ctx, caller, address(), "wrong"), ErrInvalidCredentials) {
		t.Fatal("wrong password accepted")
	}
	if !errors.Is(svc.ChangeEmail(ctx, caller, taken, "password"), ErrEmailAlreadyExists) {
		t.Fatal("duplicate accepted")
	}
	next := address()
	check(svc.ChangeEmail(ctx, caller, next, "password"))
	changed, err := repo.GetActiveUserByPublicID(ctx, u.PublicID)
	check(err)
	if changed.Email != next || changed.Nickname != "甲" || changed.IsEduVerified || changed.EmailVerifiedAt != nil || changed.AIQuotaTier != 1 || changed.TokenVersion != 2 {
		t.Fatalf("wrong profile after change")
	}
	state, ok, err := cache.GetUserAuthState(ctx, u.PublicID)
	check(err)
	if !ok || state.TokenVersion != 2 {
		t.Fatal("session not revoked")
	}
	var active int
	check(db.Raw("SELECT COUNT(*) FROM account_action_tokens WHERE user_id=? AND consumed_at IS NULL", u.ID).Row().Scan(&active))
	if active != 0 {
		t.Fatal("reset token still active")
	}
	// Two requests authenticated with the same previous version may only commit once.
	results := make(chan error, 2)
	for range 2 {
		go func() { _, err := repo.ChangeEmail(ctx, u.PublicID, 2, address()); results <- err }()
	}
	if a, b := <-results, <-results; (a == nil) == (b == nil) {
		t.Fatalf("concurrent results %v %v", a, b)
	}
	caller.TokenVersion = 3
	check(svc.ChangeEmail(ctx, caller, address(), "password"))
	caller.TokenVersion++
	if !errors.Is(svc.ChangeEmail(ctx, caller, address(), "password"), repository.ErrEmailChangeLimit) {
		t.Fatal("fourth change accepted")
	}
}
