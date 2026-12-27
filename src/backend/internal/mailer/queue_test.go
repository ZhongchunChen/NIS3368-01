package mailer_test

import (
	"bufio"
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net"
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
	check(app.Create(u).Error)
	check(users.RequestAction(ctx, u.PublicID, "", mailer.Verify))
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
	missing := mailer.Event{MessageID: mailer.Random(8), Address: u.Email, Kind: "hard_bounce", EnhancedStatus: "5.1.1", InReplyTo: mid}
	event(missing)
	var matches int
	check(db.Raw(`SELECT COUNT(*) FROM mail_outbox o WHERE provider_msg_id=? AND status='bounced' AND failure='mailbox_not_found'
 AND NOT EXISTS (SELECT 1 FROM mail_suppressions WHERE email_hash=o.recipient_hash)`, mid).Row().Scan(&matches))
	if matches != 1 {
		t.Fatal("missing mailbox receipt must not suppress future delivery")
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

func TestResendExpiryAndDeletion(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires disposable MySQL")
	}
	t.Setenv("MAIL_KEYS", "a:"+base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{7}, 32)))
	q, _ := mailer.Load()
	db := private.DB("TEST_APP_DSN")
	repo := repository.NewUserRepository(db)
	repo.Queue = q
	ctx := t.Context()
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	u := &model.User{PublicID: mailer.Random(16), Email: mailer.Random(8) + "@sub.campus.test", PasswordHash: "unused"}
	check(db.Create(u).Error)
	check(repo.RequestAction(ctx, u.PublicID, "", mailer.Verify))
	current := func() string {
		var j mailer.Job
		check(db.Raw("SELECT * FROM mail_outbox WHERE user_id=? AND status='pending'", u.ID).Scan(&j).Error)
		p, err := q.Open(j)
		check(err)
		return p.Text
	}
	old := current()
	check(db.Exec("UPDATE account_action_tokens SET created_at=NOW()-INTERVAL 2 MINUTE WHERE user_id=?", u.ID).Error)
	check(repo.RequestAction(ctx, u.PublicID, "", mailer.Verify))
	if _, _, err := repo.Confirm(ctx, old, mailer.Verify, ""); err == nil {
		t.Fatal("superseded verification accepted")
	}
	_, _, err := repo.Confirm(ctx, current(), mailer.Verify, "")
	check(err)
	me, err := repo.GetActiveUserByPublicID(ctx, u.PublicID)
	check(err)
	if me.EmailVerifiedAt == nil || me.IsEduVerified || me.AIQuotaTier != 1 {
		t.Fatal("unapproved subdomain upgraded")
	}
	check(repo.RequestAction(ctx, "", u.Email, mailer.Reset))
	expired := current()
	check(db.Exec("UPDATE account_action_tokens SET expires_at=NOW()-INTERVAL 1 SECOND WHERE user_id=?", u.ID).Error)
	if _, _, err := repo.Confirm(ctx, expired, mailer.Reset, "fake"); err == nil {
		t.Fatal("expired reset accepted")
	}
	_, err = repo.SoftDeleteAndRewriteEmail(ctx, u.PublicID, time.Now())
	check(err)
	var remaining int
	check(db.Raw("SELECT COUNT(*) FROM mail_outbox WHERE user_id=? AND payload_ciphertext IS NOT NULL", u.ID).Row().Scan(&remaining))
	if remaining != 0 {
		t.Fatal("ciphertext retained")
	}
}

func rejectingSMTP(t *testing.T, reply string) mailer.SMTP {
	t.Helper()
	s, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	go func() {
		conn, err := s.Accept()
		if err != nil {
			return
		}
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(3 * time.Second))
		fmt.Fprint(conn, "220 example.test\r\n")
		in := bufio.NewScanner(conn)
		for in.Scan() {
			if strings.HasPrefix(in.Text(), "RCPT TO:") {
				fmt.Fprint(conn, reply+"\r\n")
				return
			}
			fmt.Fprint(conn, "250 OK\r\n")
		}
	}()
	return mailer.SMTP{Addr: s.Addr().String(), Local: true}
}

func TestSMTPRecipientStatus(t *testing.T) {
	for reply, want := range map[string]string{"550 5.1.1 No such user": "mailbox_not_found", "550 5.1.1": "mailbox_not_found", "550 5.1.10 Other": "rejected", "450 4.2.0 Busy": "temporary"} {
		s := rejectingSMTP(t, reply)
		if got := s.Send(t.Context(), mailer.Message{From: "from@example.test", To: "to@example.test"}); got != want {
			t.Errorf("%s: got %s, want %s", reply, got, want)
		}
	}
}

func TestSMTPRefusal(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires disposable MySQL")
	}
	t.Setenv("MAIL_KEYS", "v1:"+base64.StdEncoding.EncodeToString(make([]byte, 32)))
	q, _ := mailer.Load()
	app := private.DB("TEST_APP_DSN")
	repo := repository.NewUserRepository(app)
	repo.Queue = q
	w := mailer.Worker{Queue: q, DB: private.DB("MAIL_DSN"), Provider: rejectingSMTP(t, "550 5.1.1 No such user"), Domain: "example.test"}
	u := &model.User{PublicID: mailer.Random(16), Email: mailer.Random(8) + "@example.test", PasswordHash: "unused"}
	if err := app.Create(u).Error; err != nil {
		t.Fatal(err)
	}
	if err := repo.RequestAction(t.Context(), u.PublicID, "", mailer.Verify); err != nil {
		t.Fatal(err)
	}
	if err := w.RunOne(t.Context()); err != nil {
		t.Fatal(err)
	}
	var n int
	err := w.DB.Raw(`SELECT COUNT(*) FROM mail_outbox o LEFT JOIN mail_suppressions s ON s.email_hash=o.recipient_hash
 WHERE o.user_id=? AND o.status='bounced' AND o.failure='mailbox_not_found' AND o.payload_ciphertext IS NULL AND s.email_hash IS NULL`, u.ID).Row().Scan(&n)
	if err != nil || n != 1 {
		t.Fatal("missing mailbox should only mark this message as bounced", err, n)
	}
}

func TestWebhookAmbiguousHeaders(t *testing.T) {
	for _, name := range []string{"X-Mail-Time", "X-Mail-Signature"} {
		req := httptest.NewRequest("POST", "/receipts", nil)
		req.Header.Add(name, "one")
		req.Header.Add(name, "two")
		rec := httptest.NewRecorder()
		mailer.Webhook{}.ServeHTTP(rec, req)
		if rec.Code != 400 {
			t.Errorf("%s: %d", name, rec.Code)
		}
	}
}
