package ops

import (
	"fmt"
	"strings"
	"unicode/utf8"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"gorm.io/gorm"
)

type change struct{ Target, Action, Reason, Body, Code, Value string }

func changed(r *gorm.DB) error {
	if r.Error != nil {
		return r.Error
	}
	if r.RowsAffected != 1 {
		return denied
	}
	return nil
}
func (s *Server) apply(tx *gorm.DB, v session, path string, in change, out map[string]any) (string, string, error) {
	switch path {
	case "accounts":
		if in.Target == v.Name {
			return "", "", denied
		}
		var role string
		if err := tx.Raw("SELECT role FROM jl_management.admin_accounts WHERE name=? AND enabled=1 FOR UPDATE", in.Target).Row().Scan(&role); err != nil {
			return "", "", err
		}
		if in.Action == "disable" {
			return role, "disabled", changed(tx.Exec("UPDATE jl_management.admin_accounts SET enabled=0,version=version+1 WHERE name=?", in.Target))
		}
		if in.Action == "role" && permissions[in.Value] != "" {
			return role, in.Value, changed(tx.Exec("UPDATE jl_management.admin_accounts SET role=?,version=version+1 WHERE name=?", in.Value, in.Target))
		}
	case "status":
		var old int
		if err := tx.Raw("SELECT status FROM users WHERE BINARY public_id=? AND deleted_at IS NULL FOR UPDATE", in.Target).Row().Scan(&old); err != nil {
			return "", "", err
		}
		if in.Action == "sync" {
			return fmt.Sprint(old), fmt.Sprint(old), nil
		}
		status := map[string]int{"block": 2, "unblock": 1}[in.Action]
		if status > 0 && status != old {
			return fmt.Sprint(old), fmt.Sprint(status), changed(tx.Exec("UPDATE users SET status=?,token_version=token_version+1 WHERE public_id=?", status, in.Target))
		}
	case "tickets":
		return s.ticket(tx, v, in, out)
	case "suppressions":
		if in.Action == "release" {
			return "active", "released", changed(tx.Exec("UPDATE mail_suppressions SET released_at=NOW(),released_by=? WHERE email_hash=? AND released_at IS NULL", v.Name, in.Target))
		}
	case "mail-jobs":
		if in.Action == "retry" {
			return "delayed", "pending", changed(tx.Exec(`UPDATE mail_outbox SET next_attempt_at=NOW() WHERE id=? AND status='pending' AND attempts>0 AND next_attempt_at>NOW() AND expires_at>NOW()
 AND NOT EXISTS(SELECT 1 FROM mail_suppressions WHERE email_hash=recipient_hash AND released_at IS NULL)`, in.Target))
		}
	}
	return "", "", denied
}
func (s *Server) ticket(tx *gorm.DB, v session, in change, out map[string]any) (string, string, error) {
	if in.Action == "dismiss" && in.Reason != "" {
		return "review", "dismissed", changed(tx.Exec("UPDATE inbound_receipts SET disposition='dismissed' WHERE id=? AND disposition='review'", in.Target))
	}
	var t struct {
		Status, Assignee, Category, Email string
		OwnerID                           uint64
		Verified, Correction              bool
	}
	res := tx.Raw(`SELECT f.status,COALESCE(f.assignee,'') assignee,f.category,f.correction,COALESCE(u.id,0) owner_id,COALESCE(u.email,'') email,u.email_verified_at IS NOT NULL verified
 FROM feedback_tickets f LEFT JOIN users u ON u.id=f.owner_id AND u.status=1 AND u.deleted_at IS NULL WHERE f.id=? FOR UPDATE`, in.Target).Scan(&t)
	if res.Error != nil || res.RowsAffected != 1 {
		return "", "", denied
	}
	if t.Assignee != "" && t.Assignee != v.Name && v.Role != "owner" {
		return "", "", denied
	}
	before := t.Status
	if in.Action == "claim" {
		return t.Assignee, v.Name, changed(tx.Exec("UPDATE feedback_tickets SET assignee=?,status='processing' WHERE id=?", v.Name, in.Target))
	}
	if t.Assignee == "" && v.Role != "owner" {
		return "", "", denied
	}
	switch in.Action {
	case "contact":
		if strings.TrimSpace(in.Reason) == "" || t.Email == "" {
			return "", "", denied
		}
		out["address"] = t.Email
		return before, before, nil
	case "correction":
		return fmt.Sprint(t.Correction), "true", changed(tx.Exec("UPDATE feedback_tickets SET correction=1 WHERE id=? AND advisor_appointment_id IS NOT NULL", in.Target))
	case "category":
		switch in.Value {
		case "account", "suggestion", "correction", "other":
			return t.Category, in.Value, changed(tx.Exec("UPDATE feedback_tickets SET category=? WHERE id=?", in.Value, in.Target))
		}
		return "", "", denied
	case "resolve":
		t.Status = "resolved"
	case "reopen":
		t.Status = "open"
	case "note", "reply":
		if strings.TrimSpace(in.Body) == "" || utf8.RuneCountInString(in.Body) > 4000 {
			return "", "", denied
		}
		source := "note"
		if in.Action == "reply" {
			source = "support"
			t.Status = "waiting"
			if t.Verified {
				if err := s.Queue.Enqueue(tx, t.OwnerID, t.Email, "reply", in.Body, in.Target, mailer.Random(32), 4320); err != nil {
					return "", "", err
				}
			}
		}
		if err := tx.Exec("INSERT INTO feedback_messages(ticket_id,source,body) VALUES(?,?,?)", in.Target, source, in.Body).Error; err != nil {
			return "", "", err
		}
	default:
		return "", "", denied
	}
	return before, t.Status, tx.Exec("UPDATE feedback_tickets SET status=?,updated_at=NOW() WHERE id=?", t.Status, in.Target).Error
}
