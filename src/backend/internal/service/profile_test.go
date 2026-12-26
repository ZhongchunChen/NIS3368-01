package service

import (
	"context"
	"encoding/base64"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"golang.org/x/crypto/bcrypt"
)

type testMailbox struct{ message mailer.Message }

func (m *testMailbox) Send(_ context.Context, msg mailer.Message) string {
	m.message = msg
	return "sent"
}

func TestProfileChanges(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires disposable MySQL")
	}
	ctx := t.Context()
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	t.Setenv("MAIL_KEYS", "k:"+base64.StdEncoding.EncodeToString(make([]byte, 32)))
	db := private.DB("TEST_APP_DSN")
	repo := repository.NewUserRepository(db)
	q, err := mailer.Load()
	check(err)
	repo.Queue = q
	mailbox := &testMailbox{}
	worker := mailer.Worker{DB: private.DB("MAIL_DSN"), Queue: q, Provider: mailbox, Domain: "example.test"}
	mgr, err := NewJWTManager("test-secret-key-at-least-32-chars", "jiaoliu-test", time.Hour)
	check(err)
	svc := NewAuthService(repo, newFakeAuthStateStore(), mgr, nil, nil)
	svc.bcryptCost = bcrypt.MinCost
	address := func() string { return mailer.Random(10) + "@example.test" }
	original := mailer.Random(10) + "@sjtu.edu.cn"
	check(svc.Register(ctx, RegisterInput{Email: original, Password: "Pass1234"}))
	if _, err := repo.GetActiveUserByEmail(ctx, original); !errors.Is(err, repository.ErrNotFound) {
		t.Fatal("account exists before confirmation")
	}
	deliver := func(to, kind string) string {
		t.Helper()
		check(worker.RunOne(ctx))
		_, token, ok := strings.Cut(mailbox.message.Body, "#"+kind+"/")
		if !ok || mailbox.message.To != to || len(token) != 64 {
			t.Fatal("unexpected delivery", kind)
		}
		return token
	}
	verify := deliver(original, "register-email")
	check(svc.ConfirmRegistration(ctx, verify))
	if !errors.Is(svc.ConfirmRegistration(ctx, verify), mailer.ErrInvalid) {
		t.Fatal("registration replay")
	}
	auth, err := svc.Login(ctx, LoginInput{Email: original, Password: "Pass1234"})
	check(err)
	caller, err := svc.AuthenticateToken(ctx, auth.AccessToken)
	check(err)
	u, err := repo.GetActiveUserByPublicID(ctx, caller.PublicID)
	check(err)
	assertProfile := func(email, school string) {
		t.Helper()
		a, err := svc.AuthenticateToken(ctx, auth.AccessToken)
		check(err)
		me, err := svc.GetProfile(ctx, u.PublicID)
		check(err)
		if !a.EmailVerified || me.Email != email || me.EmailVerifiedAt == nil || me.CampusSchool != school || me.IsEduVerified != (school != "") || (me.AIQuotaTier == 2) != (school != "") {
			t.Fatalf("verified=%t addressMatch=%t verifiedAt=%v school=%q edu=%t tier=%d", a.EmailVerified, me.Email == email, me.EmailVerifiedAt, me.CampusSchool, me.IsEduVerified, me.AIQuotaTier)
		}
	}
	assertProfile(original, "上海交通大学")
	check(svc.SetNickname(ctx, caller, "甲"))
	if !errors.Is(svc.ChangeEmail(ctx, caller, address(), "wrong"), ErrInvalidCredentials) {
		t.Fatal("wrong password accepted")
	}
	check(repo.RequestAction(ctx, "", original, mailer.Reset))
	reset := deliver(original, "reset-password")
	taken := address()
	check(db.Exec("INSERT INTO users(public_id,email,password_hash) VALUES(?,?,?)", mailer.Random(16), taken, "unused").Error)
	if !errors.Is(svc.ChangeEmail(ctx, caller, taken, "Pass1234"), ErrEmailAlreadyExists) {
		t.Fatal("duplicate email accepted")
	}
	check(db.Exec("INSERT INTO email_changes(user_id,changed_at) VALUES(?,NOW()-INTERVAL 31 DAY)", u.ID).Error)
	cool := func() {
		check(db.Exec("UPDATE account_action_tokens SET created_at=NOW()-INTERVAL 2 MINUTE WHERE user_id=?", u.ID).Error)
	}
	cool()
	// A competing registration can claim a pending target before confirmation.
	conflict := address()
	check(svc.ChangeEmail(ctx, caller, conflict, "Pass1234"))
	conflictToken := deliver(conflict, "change-email")
	check(db.Exec("INSERT INTO users(public_id,email,password_hash) VALUES(?,?,?)", mailer.Random(16), conflict, "unused").Error)
	if !errors.Is(svc.ConfirmAction(ctx, conflictToken, "", mailer.ChangeEmail, caller), repository.ErrDuplicateEmail) {
		t.Fatal("target conflict ignored")
	}
	assertProfile(original, "上海交通大学")
	cool()
	stale := address()
	check(svc.ChangeEmail(ctx, caller, stale, "Pass1234"))
	staleToken := deliver(stale, "change-email")
	cool()
	next := mailer.Random(10) + "@sub.sjtu.edu.cn"
	check(svc.ChangeEmail(ctx, caller, next, "Pass1234"))
	assertProfile(original, "上海交通大学")
	change := deliver(next, "change-email")
	if !errors.Is(svc.ConfirmAction(ctx, staleToken, "", mailer.ChangeEmail, caller), mailer.ErrInvalid) {
		t.Fatal("superseded token accepted")
	}
	if !errors.Is(svc.ConfirmAction(ctx, change, "", mailer.Verify, caller), mailer.ErrInvalid) {
		t.Fatal("purpose confused")
	}
	other := caller
	other.JTI = "different-session"
	if err := svc.ConfirmAction(ctx, change, "", mailer.ChangeEmail, other); !errors.Is(err, mailer.ErrInvalid) {
		t.Fatal("wrong session confirmed email")
	}
	assertProfile(original, "上海交通大学")
	results := make(chan error, 2)
	for range 2 {
		go func() { results <- svc.ConfirmAction(ctx, change, "", mailer.ChangeEmail, caller) }()
	}
	if a, b := <-results, <-results; !((a == nil && errors.Is(b, mailer.ErrInvalid)) || (b == nil && errors.Is(a, mailer.ErrInvalid))) {
		t.Fatal(a, b)
	}
	assertProfile(next, "")
	if me, err := svc.GetProfile(ctx, u.PublicID); err != nil || me.EmailChangeAvailableAt == "" {
		t.Fatalf("expected emailChangeAvailableAt during 30-day cooldown, got %q (%v)", me.EmailChangeAvailableAt, err)
	}
	if _, _, err = repo.Confirm(ctx, reset, mailer.Reset, "hash"); !errors.Is(err, mailer.ErrInvalid) {
		t.Fatal("old password reset still valid")
	}
	if !errors.Is(svc.ChangeEmail(ctx, caller, address(), "Pass1234"), repository.ErrEmailChangeLimit) {
		t.Fatal("cooldown bypassed")
	}
	cool()
	check(svc.RequestSessionReset(ctx, caller))
	bound := deliver(next, "account-reset")
	for _, tc := range []struct {
		kind string
		user AuthenticatedUser
	}{{mailer.Reset, caller}, {mailer.SessionReset, other}} {
		if !errors.Is(svc.ConfirmAction(ctx, bound, "NewPass9", tc.kind, tc.user), mailer.ErrInvalid) {
			t.Fatal("session reset bypass")
		}
	}
	check(svc.ConfirmAction(ctx, bound, "NewPass9", mailer.SessionReset, caller))
	if _, err := svc.AuthenticateToken(ctx, auth.AccessToken); err == nil {
		t.Fatal("reset failed to revoke session")
	}
}
