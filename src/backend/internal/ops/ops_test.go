package ops

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base32"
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
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

func TestBoundary(t *testing.T) {
	s := Server{Origin: "https://admin.test"}
	for _, bad := range []string{"origin", "host", "jwt", "method"} {
		r := httptest.NewRequest("POST", "https://admin.test/ops/v1/session", nil)
		r.Header.Set("Origin", s.Origin)
		r.Header.Set("Content-Type", "application/json")
		switch bad {
		case "origin":
			r.Header.Set("Origin", "https://app.test")
		case "host":
			r.Host = "app.test"
		case "jwt":
			r.Header.Set("Authorization", "Bearer xxx")
		case "method":
			r.Method = "PATCH"
		}
		w := httptest.NewRecorder()
		s.ServeHTTP(w, r)
		if w.Code < 400 {
			t.Fatal(bad)
		}
	}
	if allowed("support", "status") || allowed("audit", "users") || allowed("ops", "tickets") || allowed("owner", "sql") || !allowed("accounts", "status") {
		t.Fatal("role matrix")
	}
	if totp([]byte("12345678901234567890"), 1) != "287082" {
		t.Fatal("RFC 6238 vector")
	}
}
func TestOperations(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires isolated databases")
	}
	t.Setenv("MAIL_KEYS", "a:"+base64.StdEncoding.EncodeToString(make([]byte, 32)))
	q, _ := mailer.Load()
	s := Server{DB: private.DB("ADMIN_DSN"), Origin: "https://admin.test", Key: q.Keys["a"], Queue: q, Sessions: private.Redis("ADMIN_REDIS_URL"), Revocations: private.Redis("REVOCATION_REDIS_URL")}
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	name := mailer.Random(10)
	password := mailer.Random(10)
	seed, codes, err := s.Provision(name, "owner", password, "test", false)
	check(err)
	raw, err := base32.StdEncoding.DecodeString(seed)
	check(err)
	var cookie *http.Cookie
	var v session
	req := func(method, path string, input any, status int) []byte {
		t.Helper()
		b, _ := json.Marshal(input)
		r := httptest.NewRequest(method, s.Origin+"/ops/v1/"+path, bytes.NewReader(b))
		r.Header.Set("Origin", s.Origin)
		r.Header.Set("Content-Type", "application/json")
		if cookie != nil {
			r.AddCookie(cookie)
			r.Header.Set("X-CSRF-Token", v.CSRF)
		}
		rec := httptest.NewRecorder()
		s.ServeHTTP(rec, r)
		if rec.Code != status {
			t.Fatalf("%s got %d want %d", path, rec.Code, status)
		}
		if cs := rec.Result().Cookies(); len(cs) > 0 {
			cookie = cs[0]
		}
		return rec.Body.Bytes()
	}
	login := data{"Name": name, "Password": password, "Code": codes[0]}
	body := req("POST", "session", login, 200)
	if !cookie.Secure || !cookie.HttpOnly || cookie.SameSite != http.SameSiteStrictMode || cookie.Domain != "" {
		t.Fatal("cookie")
	}
	req("POST", "session", login, 401)
	req("POST", "users", data{"query": "anything"}, 403)
	req("POST", "user-directory", data{}, 403)
	check(json.Unmarshal(body, &v))
	req("POST", "user-directory", data{"size": 999}, 400)
	for _, path := range []string{"overview", "tickets", "audit", "suppressions", "mail-jobs", "accounts", "corrections"} {
		result := req("GET", path, nil, 200)
		if path == "overview" {
			var out struct{ Snapshots map[string][]data }
			check(json.Unmarshal(result, &out))
			for key, value := range out.Snapshots {
				if value == nil {
					t.Fatalf("%s snapshot query failed", key)
				}
			}
		}
	}
	db := private.DB("TEST_APP_DSN")
	email := name + "@campus.test"
	id := mailer.Random(16)
	ticket := mailer.Random(16)
	check(db.Exec("INSERT INTO users(public_id,email,password_hash,email_verified_at) VALUES(?,?,'test',NOW())", id, email).Error)
	check(db.Exec("INSERT INTO feedback_tickets(id,owner_id,category,subject) SELECT ?,id,'correction','subject' FROM users WHERE public_id=?", ticket, id).Error)
	b := req("POST", "users", data{"query": email}, 200)
	if strings.Contains(string(b), email) || !strings.Contains(string(b), id) {
		t.Fatal("lookup masking")
	}
	b = req("POST", "user-directory", data{"query": email}, 200)
	if strings.Contains(string(b), email) || !strings.Contains(string(b), id) {
		t.Fatal("directory masking")
	}
	for _, action := range []string{"claim", "note", "reply", "resolve"} {
		req("POST", "tickets", change{Target: ticket, Action: action, Body: "<b>test</b>"}, 200)
	}
	req("GET", "tickets?id="+ticket, nil, 200)
	worker := mailer.Worker{DB: private.DB("MAIL_DSN"), Queue: q, Provider: mailer.SMTP{Addr: private.Required("TEST_MAILPIT"), Local: true}, Domain: "example.test", Support: "support@example.test"}
	check(worker.RunOne(t.Context()))
	var mid string
	check(db.Raw("SELECT provider_msg_id FROM mail_outbox WHERE ticket_id=? AND status='sent'", ticket).Row().Scan(&mid))
	testReplies(t, worker, mid, email, ticket)
	code := totp(raw, time.Now().Unix()/30)
	block := change{Target: id, Action: "block", Code: code, Reason: "test"}
	reply := req("POST", "status", block, 200)
	if strings.Contains(string(reply), "warning") {
		t.Fatal("revocation sync failed")
	}
	if err := db.Exec("UPDATE users SET status=1 WHERE public_id=?", id).Error; err == nil {
		t.Fatal("app can unban users")
	}
	block.Action = "unblock"
	req("POST", "status", block, 403)
	if s.Revocations.Get(t.Context(), repository.RevocationKey(id)).Err() == nil {
		t.Fatal("ACL allows reading")
	}
	if s.Revocations.Set(t.Context(), "jiaoliu:quota:test", "1", time.Second).Err() == nil {
		t.Fatal("ACL allows quota writes")
	}
	if s.Revocations.Set(t.Context(), repository.RevocationKey(id), "1", time.Minute).Err() != nil {
		t.Fatal("ACL disallows revocation")
	}
	s.Revocations.Close()
	block.Code = totp(raw, time.Now().Unix()/30+1)
	outage := req("POST", "status", block, 200)
	if !strings.Contains(string(outage), "warning") {
		t.Fatal("missing outage warning")
	}
	var status int
	check(db.Raw("SELECT status FROM users WHERE public_id=?", id).Row().Scan(&status))
	if status != 1 {
		t.Fatal("cache failure rolled back authoritative status")
	}
	_, _, err = s.Provision(name, "owner", password, "recovery", true)
	check(err)
	req("GET", "session", nil, 401)
}
func testReplies(t *testing.T, w mailer.Worker, mid, email, ticket string) {
	hook := mailer.Webhook{DB: w.DB, Key: bytes.Repeat([]byte("z"), 32)}
	valid := mailer.Event{Kind: "reply", Address: email, InReplyTo: mid, Authenticated: true, MessageID: mailer.Random(16), Text: "hello"}
	forged := valid
	forged.Address = "other@example.test"
	forged.MessageID = mailer.Random(16)
	auto := valid
	auto.AutoSubmitted = "auto-replied"
	auto.MessageID = mailer.Random(16)
	for _, e := range []mailer.Event{forged, auto, valid, valid} {
		raw, _ := json.Marshal(e)
		stamp := fmt.Sprint(time.Now().Unix())
		mac := hmac.New(sha256.New, hook.Key)
		mac.Write([]byte(stamp + "."))
		mac.Write(raw)
		r := httptest.NewRequest("POST", "/receipts", bytes.NewReader(raw))
		r.Header.Set("X-Mail-Time", stamp)
		r.Header.Set("X-Mail-Signature", hex.EncodeToString(mac.Sum(nil)))
		rec := httptest.NewRecorder()
		hook.ServeHTTP(rec, r)
		if rec.Code != 204 {
			t.Fatalf("webhook %d", rec.Code)
		}
	}
	var n int
	db := private.DB("TEST_APP_DSN")
	if err := db.Raw("SELECT COUNT(*) FROM feedback_messages m JOIN feedback_tickets t ON m.ticket_id=t.id WHERE t.id=? AND t.status='open' AND m.source='email'", ticket).Row().Scan(&n); err != nil || n != 1 {
		t.Fatalf("thread %d %v", n, err)
	}
}

func TestAdminAmbiguousHeaders(t *testing.T) {
	s := Server{Origin: "https://admin.test"}
	for _, name := range []string{"Origin", "Authorization", "X-Real-IP", "X-CSRF-Token", "Content-Type", "Sec-Fetch-Site"} {
		req := httptest.NewRequest("POST", s.Origin+"/ops/v1/session", nil)
		req.Header.Add(name, "one")
		req.Header.Add(name, "two")
		rec := httptest.NewRecorder()
		s.ServeHTTP(rec, req)
		if rec.Code != 400 {
			t.Errorf("%s: %d", name, rec.Code)
		}
	}
}
