package ops

import (
	"errors"
	"math"
	"net/http"
	"time"

	"github.com/go-sql-driver/mysql"
	"gorm.io/gorm"
)

type traffic struct {
	Service      string  `json:"service"`
	Requests     int64   `json:"requests"`
	ClientErrors int64   `json:"client_errors"`
	ServerErrors int64   `json:"server_errors"`
	ErrorPercent float64 `json:"error_percent"`
	Availability float64 `json:"availability_percent"`
	MeanMS       float64 `json:"mean_ms"`
	LE100        int64   `json:"-"`
	LE500        int64   `json:"-"`
	LE2000       int64   `json:"-"`
	LE10000      int64   `json:"-"`
	P95          string  `json:"p95"`
}

// The histogram supports only a bound, not an exact percentile.
func (t traffic) latencyBound() string {
	if t.Requests == 0 {
		return "—"
	}
	target := t.Requests - t.Requests/20
	switch {
	case t.LE100 >= target:
		return "≤ 100 ms"
	case t.LE500 >= target:
		return "≤ 500 ms"
	case t.LE2000 >= target:
		return "≤ 2 s"
	case t.LE10000 >= target:
		return "≤ 10 s"
	default:
		return "> 10 s"
	}
}

func optionalRows(db *gorm.DB, query string) ([]data, error) {
	items, err := rows(db, query)
	var mysqlErr *mysql.MySQLError
	if errors.As(err, &mysqlErr) && (mysqlErr.Number == 1146 || mysqlErr.Number == 1142) {
		return []data{}, nil
	}
	return items, err
}

func (s *Server) runtime(db *gorm.DB, r *http.Request) (any, error) {
	ctx := r.Context()
	services := []traffic{}
	if err := db.Raw(`SELECT service,SUM(requests) requests,SUM(client_errors) client_errors,SUM(server_errors) server_errors,
   ROUND(SUM(elapsed_ms)/NULLIF(SUM(requests),0),1) mean_ms,
   SUM(le100) le100,SUM(le500) le500,SUM(le2000) le2000,SUM(le10000) le10000
   FROM ops_http_windows WHERE bucket>=UNIX_TIMESTAMP()-86400 GROUP BY service ORDER BY service`).Scan(&services).Error; err != nil {
		return nil, err
	}
	for i := range services {
		services[i].P95 = services[i].latencyBound()
		if services[i].Requests > 0 {
			errPct := 100 * float64(services[i].ServerErrors) / float64(services[i].Requests)
			services[i].ErrorPercent = math.Round(errPct*100) / 100
			services[i].Availability = math.Round((100-errPct)*100) / 100
		} else {
			services[i].Availability = 100
		}
	}
	out := data{"services": services, "sessions": s.Sessions.Ping(ctx).Err() == nil, "revocations": s.Revocations.Ping(ctx).Err() == nil}
	for name, query := range map[string]string{
		"trend": `SELECT FROM_UNIXTIME((bucket DIV 3600)*3600) hour_start,service,SUM(requests) requests,
    SUM(client_errors) client_errors,SUM(server_errors) server_errors, ROUND(SUM(elapsed_ms)/NULLIF(SUM(requests),0),1) mean_ms
    FROM ops_http_windows WHERE bucket>=UNIX_TIMESTAMP()-86400 GROUP BY hour_start,service ORDER BY hour_start DESC,service`,
		"signals": `SELECT m.metric,m.amount,m.updated_at,TIMESTAMPDIFF(SECOND,m.updated_at,NOW()) age_seconds FROM ops_metrics m
    JOIN (SELECT metric,MAX(day_key) day_key FROM ops_metrics WHERE day_key>=CURDATE()-INTERVAL 1 DAY GROUP BY metric) last_seen
    USING(metric,day_key) WHERE m.metric NOT IN ('semantic','keywords','structured') ORDER BY m.metric`,
		"matches": `SELECT day_key,SUM(IF(metric='semantic',amount,0)) semantic,SUM(IF(metric='keywords',amount,0)) keywords,
    SUM(IF(metric='structured',amount,0)) structured,
    ROUND(100*SUM(IF(metric='keywords',amount,0))/NULLIF(SUM(IF(metric IN ('semantic','keywords'),amount,0)),0),1) fallback_percent FROM ops_metrics
    WHERE metric IN ('semantic','keywords','structured') AND day_key>=CURDATE()-INTERVAL 6 DAY GROUP BY day_key ORDER BY day_key DESC`,
		"mail":       `SELECT status,COUNT(*) total,MAX(IF(status='pending',TIMESTAMPDIFF(SECOND,created_at,NOW()),0)) delay_seconds FROM mail_outbox GROUP BY status`,
		"collection": `SELECT discipline_id,batch,phase,scheduled,created_at FROM ops_collection_events ORDER BY id DESC LIMIT 40`,
		"latest": `SELECT e.discipline_id,e.phase,e.created_at, TIMESTAMPDIFF(SECOND,e.created_at,NOW()) age_seconds
    FROM ops_collection_events e JOIN (SELECT MAX(id) id FROM ops_collection_events GROUP BY discipline_id) last_seen USING(id) ORDER BY discipline_id`,
	} {
		items, err := rows(db, query)
		if err != nil {
			return nil, err
		}
		out[name] = items
	}
	for name, query := range map[string]string{
		"ranking_jobs":    `SELECT status,COUNT(*) total,MAX(IF(status IN ('pending','running'),TIMESTAMPDIFF(SECOND,created_at,NOW()),0)) delay_seconds FROM ranking_update_jobs GROUP BY status`,
		"tickets_backlog": `SELECT status,COUNT(*) total,MAX(IF(status='open',TIMESTAMPDIFF(SECOND,created_at,NOW()),0)) delay_seconds FROM feedback_tickets GROUP BY status`,
	} {
		items, err := optionalRows(db, query)
		if err != nil {
			return nil, err
		}
		out[name] = items
	}
	out["generated_at"] = time.Now().UTC()
	return out, nil
}
