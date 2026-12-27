package ops

import (
	"context"
	"crypto/hmac"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/httpguard"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

func decode(r *http.Request, dst any) bool {
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	return dec.Decode(dst) == nil && dec.Decode(new(any)) == io.EOF
}
func respond(w http.ResponseWriter, value any) {
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(value)
}
func fail(w http.ResponseWriter, status int) { http.Error(w, http.StatusText(status), status) }

type resultWriter struct {
	http.ResponseWriter
	status int
}

func (w *resultWriter) WriteHeader(status int) {
	w.status = status
	w.ResponseWriter.WriteHeader(status)
}
func (w *resultWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }

var edgeID = regexp.MustCompile("^[a-f0-9]{32}$")

func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	started := time.Now()
	result := &resultWriter{w, http.StatusOK}
	s.serve(result, r)
	if r.URL.Path != "/healthz" {
		elapsed := time.Since(started)
		s.Traffic.Record(result.status, elapsed)
		// Never log arbitrary paths or query strings (ticket IDs, search inputs).
		route := strings.TrimPrefix(r.URL.Path, "/ops/v1/")
		if route != "session" && !allowed("owner", route) {
			route = "unknown"
		}
		slog.Info("http request completed", "request_id", w.Header().Get("X-Request-ID"), "route", route, "method", r.Method, "status", result.status, "latency_ms", elapsed.Milliseconds())
	}
}

func (s *Server) serve(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	id := r.Header.Get("X-Request-ID")
	if !edgeID.MatchString(id) {
		id = mailer.Random(16)
	}
	w.Header().Set("X-Request-ID", id)
	if httpguard.Ambiguous(r.Header, "Origin", "Authorization", "Sec-Fetch-Site", "Content-Type", "X-CSRF-Token", "X-Real-IP") {
		fail(w, http.StatusBadRequest)
		return
	}
	origin, _ := url.Parse(s.Origin)
	if r.Host != origin.Host || r.Header.Get("Authorization") != "" || r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		fail(w, 403)
		return
	}
	if r.URL.Path == "/healthz" && r.Method == "GET" {
		respond(w, true)
		return
	}
	path, ok := strings.CutPrefix(r.URL.Path, "/ops/v1/")
	if !ok {
		fail(w, 404)
		return
	}
	write := r.Method == "POST" || r.Method == "DELETE"
	if write {
		if r.Header.Get("Origin") != s.Origin || r.Header.Get("Content-Type") != "application/json" {
			fail(w, 403)
			return
		}
		var maxBody int64 = 32768
		if path == "rankings" {
			maxBody = 262144
		}
		r.Body = http.MaxBytesReader(w, r.Body, maxBody)
	} else if r.Method != "GET" {
		fail(w, 405)
		return
	}
	if path == "session" && r.Method == "POST" {
		s.login(w, r, id)
		return
	}
	v, key, err := s.authenticate(r)
	if err != nil {
		fail(w, 401)
		return
	}
	if write && !hmac.Equal([]byte(v.CSRF), []byte(r.Header.Get("X-CSRF-Token"))) {
		fail(w, 403)
		return
	}
	if path == "session" {
		if r.Method == "DELETE" {
			if s.Sessions.Del(r.Context(), key).Err() != nil {
				fail(w, 503)
				return
			}
			setCookie(w, "", -1)
		}
		respond(w, v)
		return
	}
	if !allowed(v.Role, path) {
		fail(w, 403)
		return
	}
	db := s.DB.WithContext(r.Context())
	if !write {
		value, err := s.read(db, v, path, r)
		if err != nil {
			fail(w, 400)
			return
		}
		respond(w, value)
		return
	}
	// Keep all directory searches out of URLs. Exact lookup stays a separate
	// permission so other roles cannot enumerate accounts.
	if path == "user-directory" && r.Method == "POST" {
		var input directoryFilter
		if !decode(r, &input) || !input.valid() {
			fail(w, 400)
			return
		}
		value, err := s.directory(db, v, input, id)
		if err != nil {
			fail(w, 503)
			return
		}
		respond(w, value)
		return
	}
	if path == "users" && r.Method == "POST" {
		var input struct{ Query string }
		if !decode(r, &input) {
			fail(w, 400)
			return
		}
		value, err := lookup(db, v, input.Query, id)
		if err != nil {
			fail(w, 400)
			return
		}
		respond(w, value)
		return
	}
	var in change
	if r.Method != "POST" || !decode(r, &in) || len(in.Reason) > 255 || len(in.Target) > 255 || len(in.Action) > 40 {
		fail(w, 400)
		return
	}
	createAdmin := path == "accounts" && in.Action == "create"
	if createAdmin && validateProvision(in.Target, in.Value, in.Password, in.Reason) != nil {
		fail(w, http.StatusBadRequest)
		return
	}
	high := path == "status" || path == "suppressions" || path == "accounts" || path == "rankings" || path == "advisors" || path == "campus"
	if high && (strings.TrimSpace(in.Reason) == "" || !s.limit(r.Context(), "factor:"+v.Name, 10)) {
		fail(w, 403)
		return
	}
	var out = map[string]any{"ok": true}
	err = db.Transaction(func(tx *gorm.DB) error {
		var a account
		res := tx.Raw("SELECT name,secret,version FROM jl_management.admin_accounts WHERE name=? AND enabled=1 AND version=? AND role=? FOR UPDATE", v.Name, v.Version, v.Role).Scan(&a)
		if res.Error != nil || a.Name == "" {
			return denied
		}
		if high {
			if err := s.factor(tx, a, in.Code, false); err != nil {
				return err
			}
		}
		before, after, err := s.apply(tx, v, path, in, out)
		if err != nil {
			return err
		}
		return audit(tx, v.Name, in.Target, path+"."+in.Action, in.Reason, id, "ok", before, after)
	})
	if err != nil {
		action := path
		if createAdmin {
			action = "accounts.create"
		}
		audit(db, v.Name, in.Target, action, "", id, "failed", "", "")
		if errors.Is(err, staleReview) {
			s.Catalog.Invalidate()
		}
		var dbErr *mysql.MySQLError
		if errors.Is(err, denied) {
			fail(w, 403)
		} else if createAdmin && !(errors.As(err, &dbErr) && dbErr.Number == 1062) {
			fail(w, 503)
		} else if errors.Is(err, mailer.ErrLimit) {
			fail(w, 429)
		} else {
			fail(w, 409)
		}
		return
	}
	if path == "status" {
		if s.Revocations.Set(context.WithoutCancel(r.Context()), repository.RevocationKey(in.Target), "1", 6*time.Minute).Err() != nil {
			out["warning"] = "数据库已更新。缓存最迟于 5 分钟 TTL 过期，可手动触发再次同步。"
			audit(db, v.Name, in.Target, "cache_sync", "", id, "failed", "", "")
		}
	}
	respond(w, out)
}
