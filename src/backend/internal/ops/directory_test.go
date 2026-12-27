package ops

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
)

func TestDirectoryPermissionsAndFilters(t *testing.T) {
	for role := range permissions {
		if allowed(role, "user-directory") != (role == "owner") {
			t.Errorf("unexpected user directory permission for %s", role)
		}
	}
	for _, bad := range []directoryFilter{
		{Size: 1000}, {Page: -1}, {Page: 10000001}, {Status: "disabled"}, {Edu: "yes"},
		{Query: strings.Repeat("字", 129)}, {School: strings.Repeat("字", 161)}, {Detail: strings.Repeat("a", 37)},
	} {
		if bad.valid() {
			t.Errorf("invalid filter accepted: %+v", bad)
		}
	}
	f := directoryFilter{Query: "  测试%_  ", School: "交大", Status: "2", Edu: "0"}
	if !f.valid() || f.Size != 20 || f.Query != "测试%_" {
		t.Fatal(f)
	}
	sql, args := f.conditions(true)
	if strings.Contains(sql, f.Query) || !strings.Contains(sql, "deleted_at IS NULL") || len(args) != 6 {
		t.Fatal(sql, args)
	}
	if sql, args := f.conditions(false); strings.Contains(sql, "nickname") || len(args) != 5 {
		t.Fatal("legacy role query", sql, args)
	}
	out, _ := json.Marshal(directoryUser{Email: "private@example.test", Masked: "p***@example.test"})
	if strings.Contains(string(out), "private@") || !strings.Contains(string(out), "p***@") {
		t.Fatal("email masking")
	}
}

type sampleUsage struct{ service.QuotaStore }

func (sampleUsage) GetQuotaUsed(context.Context, string) (int, error) { return 2, nil }

func TestUserDirectoryMySQL(t *testing.T) {
	if os.Getenv("OPS_DISPOSABLE") != "1" {
		t.Skip("requires isolated database")
	}
	db := private.DB("TEST_APP_DSN")
	s := Server{DB: private.DB("ADMIN_DSN"), Quota: service.NewQuotaService(sampleUsage{}, time.UTC, 3, 10)}
	owner := session{Name: "directory-test", Role: "owner"}
	key := mailer.Random(10)
	// Give every row the same timestamp to check stable ordering by internal ID.
	for i := 0; i < 22; i++ {
		id := fmt.Sprintf("%s-%02d", key, i)
		if err := db.Exec(`INSERT INTO users(public_id,email,nickname,password_hash,created_at,email_verified_at,is_edu_verified,ai_quota_tier,deleted_at)
 VALUES(?,?,?,'test','2025-01-01',NOW(),?,?,IF(?,NOW(),NULL))`, id, id+"@sjtu.edu.cn", "昵称%_"+id, i == 20, 1+i/20, i == 21).Error; err != nil {
			t.Fatal(err)
		}
	}
	last := key + "-20"
	if err := s.DB.Exec("UPDATE users SET status=2 WHERE public_id=?", last).Error; err != nil {
		t.Fatal(err)
	}
	read := func(f directoryFilter) data {
		t.Helper()
		result, err := s.directory(s.DB, owner, f, mailer.Random(16))
		if err != nil {
			t.Fatal(err)
		}
		return result
	}
	first := read(directoryFilter{Query: key})
	items := first["items"].([]directoryUser)
	if len(items) != 20 || first["total"] != int64(21) || items[0].PublicID != last || items[0].School != "上海交通大学" || items[0].Tier != 2 {
		t.Fatal("page or school mismatch")
	}
	second := read(directoryFilter{Query: key, Page: 2})
	if second["page"] != 1 || second["items"].([]directoryUser)[0].PublicID != key+"-00" {
		t.Fatal("page clamp")
	}
	for _, f := range []directoryFilter{
		{Query: "昵称%_" + key, Status: "2", Edu: "1", School: "交通"},
		{Query: last + "@SJTU.EDU.CN"},
	} {
		out := read(f)
		if out["total"] != int64(1) || out["items"].([]directoryUser)[0].PublicID != last {
			t.Fatal("filter mismatch")
		}
	}
	if read(directoryFilter{Query: key, Edu: "0"})["total"] != int64(20) {
		t.Fatal("unverified filter")
	}
	detail := read(directoryFilter{Detail: last})
	body, _ := json.Marshal(detail)
	if strings.Contains(string(body), last+"@") || !strings.Contains(string(body), "***@sjtu.edu.cn") || detail["quota"].(service.QuotaStatus).Remaining != 8 {
		t.Fatal("detail mismatch")
	}
	if len(read(directoryFilter{Detail: key + "-21"})["items"].([]directoryUser)) != 0 {
		t.Fatal("deleted account visible")
	}
	if len(read(directoryFilter{})["items"].([]directoryUser)) != 20 {
		t.Fatal("default page")
	}
	if os.Getenv("TEST_LEGACY_ADMIN_DSN") != "" {
		legacy, err := s.directory(private.DB("TEST_LEGACY_ADMIN_DSN"), owner, directoryFilter{Query: last}, mailer.Random(16))
		if err != nil || legacy["total"] != int64(1) || legacy["items"].([]directoryUser)[0].Nickname != "" || legacy["nicknames"] != false {
			t.Fatal("legacy grant", err)
		}
	}
	admins, err := s.read(s.DB, owner, "accounts", httptest.NewRequest("GET", "/", nil))
	if err != nil || admins == nil {
		t.Fatal("admin list", err)
	}
	var audits int
	if err := s.DB.Raw("SELECT COUNT(*) FROM jl_management.admin_audit WHERE action='user.detail' AND target=?", last).Row().Scan(&audits); err != nil || audits != 1 {
		t.Fatal("audit", err)
	}
}
