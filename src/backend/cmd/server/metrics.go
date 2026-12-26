package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"sync/atomic"
	"time"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/httpguard"
)

type observation struct {
	Semantic, Keywords, Structured atomic.Int64
	redis                          func(context.Context) error
}

func (o *observation) record(mode string) {
	switch mode {
	case "semantic":
		o.Semantic.Add(1)
	case "keywords":
		o.Keywords.Add(1)
	case "structured":
		o.Structured.Add(1)
	}
}

// Only aggregate counts cross the site boundary. No query, account or provider
// error is persisted. A slow health check must never delay a match.
func (o *observation) run(ctx context.Context, db *gorm.DB, base string) {
	tick := time.NewTicker(30 * time.Second)
	defer tick.Stop()
	for {
		o.flush(ctx, db, base)
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}
func (o *observation) flush(parent context.Context, db *gorm.DB, base string) {
	ctx, stop := context.WithTimeout(parent, 5*time.Second)
	defer stop()
	db = db.WithContext(ctx)
	for key, counter := range map[string]*atomic.Int64{
		"semantic":   &o.Semantic,
		"keywords":   &o.Keywords,
		"structured": &o.Structured,
	} {
		n := counter.Swap(0)
		if n > 0 && db.Exec("INSERT INTO ops_metrics(day_key,metric,amount) VALUES(CURDATE(),?,?) ON DUPLICATE KEY UPDATE amount=amount+?,updated_at=NOW()", key, n, n).Error != nil {
			counter.Add(n)
		}
	}
	gauges := map[string]int{"app": 1, "ai": 0}
	if sqlDB, err := db.DB(); err == nil {
		pool := sqlDB.Stats()
		gauges["mysql_open"] = pool.OpenConnections
		gauges["mysql_in_use"] = pool.InUse
		gauges["mysql_waits"] = int(pool.WaitCount)
	}
	if o.redis != nil {
		probe, done := context.WithTimeout(ctx, time.Second)
		gauges["redis"] = 0
		if o.redis(probe) == nil {
			gauges["redis"] = 1
		}
		done()
	}
	if base != "" {
		probe, done := context.WithTimeout(ctx, 2*time.Second)
		defer done()
		if req, err := http.NewRequestWithContext(probe, "GET", strings.TrimRight(base, "/")+"/healthz", nil); err == nil {
			if res, err := (&http.Client{CheckRedirect: httpguard.NoRedirect}).Do(req); err == nil {
				defer res.Body.Close()
				var health struct {
					Data struct {
						Status string
						Sync   struct {
							Coverage map[string]struct{ Indexed, Total int }
						} `json:"vector_sync"`
					}
				}
				if res.StatusCode == 200 && json.NewDecoder(io.LimitReader(res.Body, 65536)).Decode(&health) == nil && health.Data.Status == "ok" {
					gauges["ai"] = 1
					for _, discipline := range discipline.IDs() {
						if c, ok := health.Data.Sync.Coverage[discipline]; ok && c.Total >= c.Indexed && c.Indexed >= 0 {
							gauges[discipline+"_indexed"] = c.Indexed
							gauges[discipline+"_total"] = c.Total
						}
					}
				}
			}
		}
	}
	for k, n := range gauges {
		db.Exec("INSERT INTO ops_metrics(day_key,metric,amount) VALUES(CURDATE(),?,?) ON DUPLICATE KEY UPDATE amount=?,updated_at=NOW()", k, n, n)
	}
}
