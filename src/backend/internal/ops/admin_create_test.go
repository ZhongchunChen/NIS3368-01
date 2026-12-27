package ops

import (
	"bytes"
	"encoding/base32"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
)

func TestCreateAdminPermissions(t *testing.T) {
	for role := range permissions {
		if allowed(role, "accounts") != (role == "owner") {
			t.Fatal(role)
		}
	}
	if err := validateProvision("member", "support", "sample-password", "staff"); err != nil {
		t.Fatal(err)
	}
	for _, fields := range [][4]string{
		{"bad name", "ops", "sample-password", "staff"},
		{"member", "invalid", "sample-password", "staff"},
		{"member", "ops", strings.Repeat("测", 25), "staff"},
		{"member", "ops", "sample-password", "  "},
	} {
		if validateProvision(fields[0], fields[1], fields[2], fields[3]) == nil {
			t.Fatal("unexpected valid input")
		}
	}
}

func TestCreateAdminHTTP(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires isolated MySQL and Redis")
	}
	key, err := mailer.Cipher(base64.StdEncoding.EncodeToString(make([]byte, 32)))
	if err != nil {
		t.Fatal(err)
	}
	s := Server{DB: private.DB("ADMIN_DSN"), Sessions: private.Redis("ADMIN_REDIS_URL"), Origin: "https://admin.test", Key: key}
	defer s.Sessions.Close()
	owner, password := mailer.Random(8), mailer.Random(12)
	seed, codes, err := s.Provision(owner, "owner", password, "fixture", false)
	if err != nil {
		t.Fatal(err)
	}
	var cookie *http.Cookie
	var v session
	req := func(path string, input any, want int) []byte {
		t.Helper()
		method := "POST"
		if input == nil {
			method = "GET"
		}
		body, _ := json.Marshal(input)
		r := httptest.NewRequest(method, s.Origin+"/ops/v1/"+path, bytes.NewReader(body))
		r.Header.Set("Origin", s.Origin)
		r.Header.Set("Content-Type", "application/json")
		if cookie != nil {
			r.AddCookie(cookie)
			r.Header.Set("X-CSRF-Token", v.CSRF)
		}
		w := httptest.NewRecorder()
		s.ServeHTTP(w, r)
		if w.Code != want || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("%s returned %d, want %d", path, w.Code, want)
		}
		if cookies := w.Result().Cookies(); len(cookies) > 0 {
			cookie = cookies[0]
		}
		if path == "session" && want == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), &v); err != nil {
				t.Fatal(err)
			}
		}
		return w.Body.Bytes()
	}
	codeFor := func(secret string) string {
		t.Helper()
		raw, err := base32.StdEncoding.DecodeString(secret)
		if err != nil {
			t.Fatal("bad setup key")
		}
		return totp(raw, time.Now().Unix()/30)
	}
	req("session", data{"Name": owner, "Password": password, "Code": codes[0]}, 200)
	in := change{Action: "create", Target: mailer.Random(8), Password: mailer.Random(16), Reason: "new colleague", Value: "data"}
	req("accounts", in, 403)
	in.Code = codeFor(seed)
	in.Value = "invalid"
	req("accounts", in, 400)
	in.Value = "data"
	body := req("accounts", in, 200)
	var setup struct {
		SetupKey      string
		RecoveryCodes []string
	}
	if err := json.Unmarshal(body, &setup); err != nil || len(setup.RecoveryCodes) != 8 || len(setup.SetupKey) != 32 || bytes.Contains(body, []byte(in.Password)) {
		t.Fatal("bad setup response")
	}
	req("accounts", in, 403)
	raw, _ := base32.StdEncoding.DecodeString(seed)
	in.Code = totp(raw, time.Now().Unix()/30+1)
	req("accounts", in, 409)
	list := req("accounts", nil, 200)
	log := req("audit?target="+in.Target, nil, 200)
	if !bytes.Contains(log, []byte("accounts.create")) || !bytes.Contains(log, []byte(owner)) {
		t.Fatal("missing audit")
	}
	for _, value := range []string{in.Password, setup.SetupKey, setup.RecoveryCodes[0]} {
		if bytes.Contains(log, []byte(value)) || bytes.Contains(list, []byte(value)) {
			t.Fatal("setup material retained in list or audit")
		}
	}
	req("session", data{"Name": in.Target, "Password": in.Password, "Code": codeFor(setup.SetupKey)}, 200)
	if v.Role != "data" {
		t.Fatal("incorrect role")
	}
	req("accounts", in, 403)
	req("accounts", nil, 403)
	req("campus?summary=1", nil, 200)
	req("rankings?summary=1", nil, 200)
	req("session", data{"Name": in.Target, "Password": in.Password, "Code": setup.RecoveryCodes[0]}, 200)
	req("session", data{"Name": in.Target, "Password": in.Password, "Code": setup.RecoveryCodes[0]}, 401)
}
