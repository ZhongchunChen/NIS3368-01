package mailer_test

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

func TestWebhookRejectsForgery(t *testing.T) {
	req := httptest.NewRequest("POST", "/receipts", strings.NewReader("{}"))
	req.Header.Set("X-Mail-Time", fmt.Sprint(time.Now().Unix()))
	rec := httptest.NewRecorder()
	mailer.Webhook{Key: make([]byte, 32)}.ServeHTTP(rec, req)
	if rec.Code != 401 {
		t.Fatal(rec.Code)
	}
}
func TestActionLifecycle(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires isolated MySQL and Mailpit")
	}
	t.Setenv("MAIL_KEYS", "a:"+base64.StdEncoding.EncodeToString(make([]byte, 32)))
	ctx := context.Background()
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	q, err := mailer.Load()
	check(err)
	app := private.DB("TEST_APP_DSN")
	db := private.DB("MAIL_DSN")
	users := repository.NewUserRepository(app)
	users.Queue = q
	w := mailer.Worker{DB: db, Queue: q, Provider: mailer.SMTP{Addr: private.Required("TEST_MAILPIT"), Local: true}, Notify: "notify@example.test", Support: "support@example.test", Domain: "example.test", Origin: "https://app.test"}
	check(w.Sweep(ctx))
	u := &model.User{PublicID: mailer.Random(16), Email: mailer.Random(8) + "@campus.test", PasswordHash: "unused"}
	check(users.CreateUser(ctx, u))
	pending := func() string {
		var j mailer.Job
		check(db.Raw("SELECT * FROM mail_outbox WHERE user_id=? AND status='pending'", u.ID).Scan(&j).Error)
		p, err := q.Open(j)
		check(err)
		j.UserID++
		if _, err = q.Open(j); err == nil {
			t.Fatal("AAD mismatch accepted")
		}
		return p.Text
	}
	token := pending()
	if users.RequestAction(ctx, u.PublicID, "", mailer.Verify) == nil {
		t.Fatal("cooldown bypass")
	}
	check(w.RunOne(ctx))
	var mid string
	check(db.Raw("SELECT provider_msg_id FROM mail_outbox WHERE user_id=? AND status='sent' AND payload_ciphertext IS NULL", u.ID).Row().Scan(&mid))
	res, err := http.Get(private.Required("TEST_MAILPIT_HTTP") + "/api/v1/message/latest")
	check(err)
	defer res.Body.Close()
	var latest struct{ Text string }
	check(json.NewDecoder(res.Body).Decode(&latest))
	if !strings.Contains(latest.Text, "#verify-email/"+token) {
		t.Fatal("missing verification link")
	}
	if _, _, err = users.Confirm(ctx, token, mailer.Reset, "fake"); err == nil {
		t.Fatal("wrong purpose")
	}
	results := make(chan error, 2)
	for range 2 {
		go func() { _, _, err := users.Confirm(ctx, token, mailer.Verify, ""); results <- err }()
	}
	if (<-results == nil) == (<-results == nil) {
		t.Fatal("expected exactly one successful verification")
	}
	me, err := users.GetActiveUserByPublicID(ctx, u.PublicID)
	check(err)
	if me.EmailVerifiedAt == nil || !me.IsEduVerified || me.AIQuotaTier != 2 {
		t.Fatal("campus upgrade missing")
	}
	hook := mailer.Webhook{DB: db, Key: bytes.Repeat([]byte("k"), 32)}
	event := func(e mailer.Event) {
		data, _ := json.Marshal(e)
		stamp := fmt.Sprint(time.Now().Unix())
		mac := hmac.New(sha256.New, hook.Key)
		mac.Write([]byte(stamp + "."))
		mac.Write(data)
		req := httptest.NewRequest("POST", "/receipts", bytes.NewReader(data))
		req.Header.Set("X-Mail-Time", stamp)
		req.Header.Set("X-Mail-Signature", hex.EncodeToString(mac.Sum(nil)))
		rec := httptest.NewRecorder()
		hook.ServeHTTP(rec, req)
		if rec.Code != 204 {
			t.Fatalf("receipt status %d", rec.Code)
		}
	}
	bounce := mailer.Event{MessageID: mailer.Random(8), Address: u.Email, Kind: "hard_bounce", InReplyTo: mid}
	event(bounce)
	event(bounce)
	check(users.RequestAction(ctx, "", u.Email, mailer.Reset))
	reset := pending()
	check(w.RunOne(ctx))
	var count int
	check(db.Raw("SELECT COUNT(*) FROM mail_outbox WHERE user_id=? AND status='suppressed' AND payload_ciphertext IS NULL", u.ID).Row().Scan(&count))
	if count != 1 {
		t.Fatal("suppression failed")
	}
	_, state, err := users.Confirm(ctx, reset, mailer.Reset, "updated")
	check(err)
	if state.TokenVersion != 2 {
		t.Fatal("reset version")
	}
	_, err = users.SoftDeleteAndRewriteEmail(ctx, u.PublicID, time.Now())
	check(err)
}
