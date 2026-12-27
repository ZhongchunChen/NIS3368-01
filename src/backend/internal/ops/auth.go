// Package ops implements the independently deployed administrative API.
package ops

import (
	"context"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/sha1"
	"encoding/base32"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/redis/go-redis/v9"
	"golang.org/x/crypto/bcrypt"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

type Server struct {
	Traffic               *telemetry.Counter
	DB                    *gorm.DB
	Sessions, Revocations *redis.Client
	Key                   cipher.AEAD
	Queue                 *mailer.Queue
	Catalog               *discipline.Store
	Quota                 *service.QuotaService
	Origin                string
}
type account struct {
	Name, Role           string
	PasswordHash, Secret []byte
	Version              int
}
type session struct {
	Name, Role, CSRF string
	Version          int
	Until            int64
}

const cookieName = "__Host-admin"

var denied = errors.New("access denied")
var nameOK = regexp.MustCompile("^[a-zA-Z0-9_.-]{1,64}$")
var permissions = map[string]string{
	"support":  "overview users tickets",
	"accounts": "overview users status",
	"ops":      "overview runtime mail-jobs suppressions rankings campus",
	"data":     "overview corrections rankings advisors quality campus",
	"audit":    "audit",
	"owner":    "overview runtime users user-directory status tickets corrections mail-jobs suppressions rankings audit accounts advisors quality campus",
}

func allowed(role, permission string) bool {
	return slices.Contains(strings.Fields(permissions[role]), permission)
}
func audit(tx *gorm.DB, actor, target, action, reason, id, result, before, after string) error {
	return tx.Exec(`INSERT INTO jl_management.admin_audit(actor,target,action,reason,request_id,result,before_state,after_state)
 VALUES(?,?,?,?,?,?,?,?)`, actor, target, action, reason, id, result, before, after).Error
}

// ProvisionError contains only fixed messages safe to show on the CLI.
type ProvisionError string

func (e ProvisionError) Error() string { return string(e) }

func validateProvision(name, role, password, reason string) error {
	switch {
	case !nameOK.MatchString(name):
		return ProvisionError("invalid administrator name")
	case permissions[role] == "":
		return ProvisionError("unknown administrator role")
	case password == "":
		return ProvisionError("empty password on stdin")
	case len(password) < 12 || len(password) > 72 || strings.TrimSpace(password) == "":
		return ProvisionError("password must be 12-72 bytes")
	case strings.TrimSpace(reason) == "":
		return ProvisionError("reason required")
	}
	return nil
}

// Provision is the CLI entry point. Recovery remains CLI-only.
func (s *Server) Provision(name, role, password, reason string, recovering bool) (string, []string, error) {
	if err := validateProvision(name, role, password, reason); err != nil {
		return "", nil, err
	}
	var seed string
	var codes []string
	err := s.DB.Transaction(func(tx *gorm.DB) error {
		var err error
		seed, codes, err = s.writeAdmin(tx, name, role, password, recovering)
		if err != nil {
			return err
		}
		action := "create"
		if recovering {
			action = "recover"
		}
		return audit(tx, "cli", name, action, reason, mailer.Random(16), "ok", "", role)
	})
	if err != nil {
		return "", nil, err
	}
	return seed, codes, nil
}

// The caller owns the transaction including the audit event. Only return the
// setup material to the operator after that transaction commits.
func (s *Server) writeAdmin(tx *gorm.DB, name, role, password string, recovering bool) (string, []string, error) {
	hash, err := bcrypt.GenerateFromPassword([]byte(password), 12)
	if err != nil {
		return "", nil, err
	}
	raw, _ := hex.DecodeString(mailer.Random(20))
	secret := s.Key.Seal(nil, nil, raw, []byte(name))
	if recovering {
		res := tx.Exec("UPDATE jl_management.admin_accounts SET secret=?,password_hash=?,last_step=0,version=version+1 WHERE name=? AND role=? AND enabled=1", secret, hash, name, role)
		if res.Error != nil {
			return "", nil, res.Error
		}
		if res.RowsAffected != 1 {
			return "", nil, ProvisionError("no enabled administrator matches this name and role")
		}
		if err := tx.Exec("DELETE FROM jl_management.recovery_codes WHERE name=?", name).Error; err != nil {
			return "", nil, err
		}
	} else if err := tx.Exec("INSERT INTO jl_management.admin_accounts(name,role,password_hash,secret) VALUES(?,?,?,?)", name, role, hash, secret).Error; err != nil {
		return "", nil, err
	}
	codes := make([]string, 8)
	for i := range codes {
		codes[i] = mailer.Random(16)
		if err := tx.Exec("INSERT INTO jl_management.recovery_codes VALUES(?,?)", name, mailer.Digest(codes[i])).Error; err != nil {
			return "", nil, err
		}
	}
	return base32.StdEncoding.EncodeToString(raw), codes, nil
}

// RFC 6238 with the standard 30-second authenticator profile.
func totp(secret []byte, step int64) string {
	mac := hmac.New(sha1.New, secret)
	mac.Write(binary.BigEndian.AppendUint64(nil, uint64(step)))
	sum := mac.Sum(nil)
	offset := sum[len(sum)-1] & 15
	return fmt.Sprintf("%06d", (binary.BigEndian.Uint32(sum[offset:])&0x7fffffff)%1000000)
}
func (s *Server) factor(tx *gorm.DB, a account, code string, recovery bool) error {
	if recovery && len(code) == 32 {
		res := tx.Exec("DELETE FROM jl_management.recovery_codes WHERE name=? AND digest=?", a.Name, mailer.Digest(code))
		if res.Error == nil && res.RowsAffected == 1 {
			return nil
		}
		return denied
	}
	raw, err := s.Key.Open(nil, nil, a.Secret, []byte(a.Name))
	if err != nil {
		return denied
	}
	now := time.Now().Unix() / 30
	for _, step := range []int64{now, now - 1, now + 1} {
		if hmac.Equal([]byte(totp(raw, step)), []byte(code)) {
			r := tx.Exec("UPDATE jl_management.admin_accounts SET last_step=? WHERE name=? AND version=? AND enabled=1 AND last_step<?", step, a.Name, a.Version, step)
			if r.Error == nil && r.RowsAffected == 1 {
				return nil
			}
		}
	}
	return denied
}
func (s *Server) limit(ctx context.Context, key string, n int64) bool {
	counts, err := s.Sessions.Eval(ctx, "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],300) end;return n", []string{"attempt:" + mailer.Digest(key)}).Int64()
	return err == nil && counts <= n
}
func sessionKey(cookie string) string { return "session:" + mailer.Digest(cookie) }
func (s *Server) login(w http.ResponseWriter, r *http.Request, id string) {
	var in struct{ Name, Password, Code string }
	if !decode(r, &in) || !nameOK.MatchString(in.Name) {
		fail(w, 400)
		return
	}
	ctx := r.Context()
	if !s.limit(ctx, "ip:"+r.Header.Get("X-Real-IP"), 40) || !s.limit(ctx, "user:"+in.Name, 8) {
		fail(w, 429)
		return
	}
	db := s.DB.WithContext(ctx)
	var a account
	action := "login"
	if len(in.Code) == 32 {
		action = "recovery_login"
	}
	err := db.Transaction(func(tx *gorm.DB) error {
		res := tx.Raw("SELECT name,password_hash,secret,role,version FROM jl_management.admin_accounts WHERE name=? AND enabled=1", in.Name).Scan(&a)
		if res.Error != nil || a.Name == "" || bcrypt.CompareHashAndPassword(a.PasswordHash, []byte(in.Password)) != nil {
			return denied
		}
		if err := s.factor(tx, a, in.Code, true); err != nil {
			return err
		}
		return audit(tx, in.Name, in.Name, action, "", id, "ok", "", "")
	})
	if err != nil {
		audit(db, in.Name, in.Name, action, "", id, "denied", "", "")
		fail(w, 401)
		return
	}
	v := session{a.Name, a.Role, mailer.Random(32), a.Version, time.Now().Add(8 * time.Hour).Unix()}
	raw, _ := json.Marshal(v)
	token := mailer.Random(32)
	if old, err := r.Cookie(cookieName); err == nil {
		s.Sessions.Del(ctx, sessionKey(old.Value))
	}
	if s.Sessions.Set(ctx, sessionKey(token), raw, 15*time.Minute).Err() != nil {
		fail(w, 503)
		return
	}
	setCookie(w, token, 28800)
	respond(w, v)
}
func setCookie(w http.ResponseWriter, token string, age int) {
	http.SetCookie(w, &http.Cookie{Name: cookieName, Value: token, MaxAge: age, Path: "/", HttpOnly: true, Secure: true, SameSite: http.SameSiteStrictMode})
}
func (s *Server) authenticate(r *http.Request) (session, string, error) {
	var v session
	c, err := r.Cookie(cookieName)
	if err != nil {
		return v, "", denied
	}
	key := sessionKey(c.Value)
	var raw []byte
	if r.Method == http.MethodGet && r.URL.Path == "/ops/v1/runtime" && r.URL.Query().Get("watch") == "1" {
		// Background status checks must not extend an idle administrator's session.
		raw, err = s.Sessions.Get(r.Context(), key).Bytes()
	} else {
		raw, err = s.Sessions.GetEx(r.Context(), key, 15*time.Minute).Bytes()
	}
	if err != nil || json.Unmarshal(raw, &v) != nil || time.Now().Unix() >= v.Until {
		return v, key, denied
	}
	var role string
	if err := s.DB.WithContext(r.Context()).Raw("SELECT role FROM jl_management.admin_accounts WHERE name=? AND enabled=1 AND version=?", v.Name, v.Version).Row().Scan(&role); err != nil || role != v.Role {
		return v, key, denied
	}
	return v, key, nil
}
