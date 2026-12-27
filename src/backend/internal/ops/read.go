package ops

import (
	"net/http"
	"strconv"
	"strings"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
)

type data = map[string]any

const campusSummarySQL = "SELECT school,COUNT(*) domains FROM campus_domains GROUP BY school ORDER BY school"
const rankingSummarySQL = `SELECT status,COUNT(*) total,MAX(IF(status='pending',TIMESTAMPDIFF(SECOND,created_at,NOW()),0)) delay_seconds FROM ranking_update_jobs GROUP BY status`

func rows(db *gorm.DB, query string, args ...any) ([]data, error) {
	result := []data{}
	err := db.Raw(query, args...).Scan(&result).Error
	return result, err
}

func (s *Server) read(db *gorm.DB, v session, path string, r *http.Request) (any, error) {
	p := r.URL.Query()
	page, _ := strconv.Atoi(p.Get("page"))
	offset := min(max(page, 0), 10000) * 50
	switch path {
	case "runtime":
		return s.runtime(db, r)
	case "quality":
		return s.quality(db, r)
	case "advisors":
		return s.readAdvisors(db, r, offset)
	case "overview":
		return s.overview(db, v, r)
	case "accounts":
		return rows(db, "SELECT name,role,enabled,OCTET_LENGTH(secret)>0 AS totp_enabled FROM jl_management.admin_accounts ORDER BY name LIMIT 50 OFFSET ?", offset)
	case "users":
		// A lookup uses POST to keep email addresses out of URL logs.
		return nil, denied
	case "audit":
		sql := "SELECT actor,target,action,reason,result,request_id,before_state,after_state,created_at FROM jl_management.admin_audit WHERE 1=1"
		var args []any
		for _, k := range []string{"actor", "target", "result", "request_id"} {
			if p.Get(k) != "" {
				sql += " AND " + k + "=?"
				args = append(args, p.Get(k))
			}
		}
		if p.Get("from") != "" {
			sql += " AND created_at>=?"
			args = append(args, p.Get("from"))
		}
		if p.Get("to") != "" {
			sql += " AND created_at<DATE_ADD(?,INTERVAL 1 DAY)"
			args = append(args, p.Get("to"))
		}
		return rows(db, sql+" ORDER BY id DESC LIMIT 50 OFFSET ?", append(args, offset)...)
	case "mail-jobs":
		status := p.Get("status")
		return rows(db, `SELECT id,template_type,masked,status,failure,attempts,next_attempt_at,expires_at
 FROM mail_outbox WHERE (?='' OR status=?) ORDER BY id DESC LIMIT 50 OFFSET ?`, status, status, offset)
	case "suppressions":
		return rows(db, "SELECT masked,email_hash,reason,created_at FROM mail_suppressions WHERE released_at IS NULL ORDER BY created_at DESC LIMIT 50 OFFSET ?", offset)
	case "campus":
		if p.Get("summary") == "1" {
			return rows(db, campusSummarySQL)
		}
		return s.readCampus(db, r, offset)
	case "corrections":
		st := strings.TrimSpace(p.Get("status"))
		if st != "" && st != "open" && st != "processing" && st != "waiting" && st != "resolved" {
			return nil, denied
		}
		return rows(db, `SELECT f.id,f.advisor_appointment_id,f.subject,f.category,f.status,
 (SELECT COUNT(*) FROM advisor_revisions r WHERE r.ticket_id=f.id) revisions,f.updated_at
 FROM feedback_tickets f WHERE f.correction=1 AND (?='' OR f.status=?)
 ORDER BY f.updated_at DESC,f.id LIMIT 50 OFFSET ?`, st, st, offset)
	case "rankings":
		if p.Get("summary") == "1" {
			return rows(db, rankingSummarySQL)
		}
		releases, err := rows(db, `SELECT release_id,provider,discipline_id,edition_year,subject_label,status,origin,row_count,
 CAST(diff_summary AS CHAR) diff_summary,observed_at,published_at,published_by
 FROM ranking_releases ORDER BY observed_at DESC,release_id DESC LIMIT 50 OFFSET ?`, offset)
		if err != nil {
			return nil, err
		}
		jobs, err := rows(db, `SELECT id,provider,discipline_id,edition_year,mode,status,requested_by,request_reason,
 release_id,CAST(diff_summary AS CHAR) diff_summary,error_message,created_at,approved_by
 FROM ranking_update_jobs ORDER BY id DESC LIMIT 50 OFFSET ?`, offset)
		if err != nil {
			return nil, err
		}
		return data{"releases": releases, "jobs": jobs}, nil
	case "tickets":
		if p.Get("review") == "1" {
			return rows(db, "SELECT id,kind,body,created_at FROM inbound_receipts WHERE disposition='review' ORDER BY id DESC LIMIT 50 OFFSET ?", offset)
		}
		scope := "(assignee IS NULL OR assignee=? OR ?='owner')"
		if id := p.Get("id"); id != "" {
			var appt string
			if err := db.Raw("SELECT COALESCE(advisor_appointment_id,'') FROM feedback_tickets WHERE id=? AND "+scope, id, v.Name, v.Role).Row().Scan(&appt); err != nil {
				return nil, err
			}
			messages, err := rows(db, "SELECT source,body,created_at FROM feedback_messages WHERE ticket_id=? ORDER BY id", id)
			if err != nil {
				return nil, err
			}
			out := data{"messages": messages, "appointment": appt}
			if appt != "" && s.Catalog != nil {
				if cat, err := s.Catalog.Load(r.Context()); err == nil {
					out["advisor"] = cat.ByID[appt]
				}
			}
			return out, nil
		}
		return rows(db, "SELECT id,category,subject,advisor_appointment_id,status,assignee,correction,updated_at FROM feedback_tickets WHERE "+scope+" AND (?='' OR category=?) AND (?='' OR status=?) ORDER BY updated_at DESC,id LIMIT 50 OFFSET ?", v.Name, v.Role, p.Get("category"), p.Get("category"), p.Get("status"), p.Get("status"), offset)
	}
	return nil, denied
}
func lookup(db *gorm.DB, v session, query, id string) (any, error) {
	query = strings.TrimSpace(query)
	if len(query) < 1 || len(query) > 128 {
		return nil, denied
	}
	var result []data
	err := db.Transaction(func(tx *gorm.DB) error {
		var err error
		result, err = rows(tx, `SELECT public_id,email,email_verified_at,is_edu_verified,ai_quota_tier,status,created_at FROM users WHERE deleted_at IS NULL AND (BINARY public_id=? OR BINARY email=?) LIMIT 1`, query, strings.ToLower(query))
		if err != nil {
			return err
		}
		if len(result) == 0 {
			return nil
		}
		item := result[0]
		item["email"] = mailer.Mask(item["email"].(string))
		return audit(tx, v.Name, item["public_id"].(string), "lookup", "", id, "ok", "", "")
	})
	return result, err
}

var overviewSnapshotsSQL = map[string]string{
	"cs":               `SELECT snapshot_date day,(SELECT COUNT(*) FROM faculty f WHERE f.snapshot_date=s.snapshot_date AND COALESCE(f.profile->>'$.mock','false')<>'true') total FROM faculty_snapshots s WHERE COALESCE(manifest->>'$.mock','false')<>'true' ORDER BY snapshot_date DESC LIMIT 2`,
	"math":             `SELECT observed_on day,(SELECT COUNT(*) FROM math_appointments f WHERE f.snapshot_id=s.snapshot_id) total FROM math_snapshots s WHERE method_version='journal-fractional-v1' ORDER BY captured_at DESC,snapshot_id DESC LIMIT 2`,
	"microelectronics": `SELECT observed_on day,(SELECT COUNT(*) FROM micro_faculty f WHERE f.snapshot_id=s.snapshot_id) total FROM micro_snapshots s ORDER BY observed_on DESC,batch_no DESC LIMIT 2`,
	"bio":              `SELECT observed_on day,(SELECT COUNT(*) FROM bio_faculty f WHERE f.snapshot_id=s.snapshot_id) total FROM bio_snapshots s ORDER BY observed_on DESC,batch_no DESC LIMIT 2`,
}

func (s *Server) overview(db *gorm.DB, v session, r *http.Request) (any, error) {
	tickets, err := rows(db, `SELECT status,COUNT(*) total FROM feedback_tickets
 WHERE (?<>'support' OR assignee IS NULL OR assignee=?) GROUP BY status`, v.Role, v.Name)
	if err != nil {
		return nil, err
	}
	out := data{"tickets": tickets}
	if v.Role == "support" || v.Role == "accounts" {
		return out, nil
	}
	out["sessions"] = s.Sessions.Ping(r.Context()).Err() == nil
	out["revocations"] = s.Revocations.Ping(r.Context()).Err() == nil
	for name, sql := range map[string]string{
		"mail":        `SELECT status,COUNT(*) total,MAX(IF(status='pending',TIMESTAMPDIFF(SECOND,created_at,NOW()),0)) delay_seconds FROM mail_outbox GROUP BY status`,
		"suppressed":  "SELECT COUNT(*) total FROM mail_suppressions WHERE released_at IS NULL",
		"campus":      campusSummarySQL,
		"metrics":     "SELECT metric,amount,updated_at FROM ops_metrics WHERE day_key=CURDATE() ORDER BY metric",
		"degradation": "SELECT ROUND(100*SUM(IF(metric='keywords',amount,0))/NULLIF(SUM(amount),0),2) percent_today FROM ops_metrics WHERE day_key=CURDATE() AND metric IN ('semantic','keywords')",
	} {
		items, err := rows(db, sql)
		if err != nil {
			return nil, err
		}
		out[name] = items
	}
	snapshots := data{}
	for name, sql := range overviewSnapshotsSQL {
		items, err := rows(db, sql)
		if err != nil {
			snapshots[name] = nil
		} else {
			snapshots[name] = items
		}
	}
	out["snapshots"] = snapshots
	return out, nil
}
