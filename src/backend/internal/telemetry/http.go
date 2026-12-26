// Package telemetry records bounded aggregates without path, client or request labels.
package telemetry

import (
	"context"
	"log/slog"
	"os"
	"sync"
	"time"

	"gorm.io/gorm"
)

func ConfigureLogs(service string) {
	handler := slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{ReplaceAttr: func(_ []string, a slog.Attr) slog.Attr {
		if a.Key == slog.TimeKey {
			a.Key = "ts"
		}
		return a
	}})
	slog.SetDefault(slog.New(handler).With("service", service))
}

type counts struct {
	Requests, ClientErrors, ServerErrors, ElapsedMS int64
	LE100, LE500, LE2000, LE10000                   int64
}

func (c *counts) add(x counts) {
	c.Requests += x.Requests
	c.ClientErrors += x.ClientErrors
	c.ServerErrors += x.ServerErrors
	c.ElapsedMS += x.ElapsedMS
	c.LE100 += x.LE100
	c.LE500 += x.LE500
	c.LE2000 += x.LE2000
	c.LE10000 += x.LE10000
}

type Counter struct {
	mu      sync.Mutex
	windows map[int64]counts
}

func (c *Counter) Record(status int, latency time.Duration) {
	if c == nil {
		return
	}
	n := counts{Requests: 1, ElapsedMS: latency.Milliseconds()}
	switch {
	case status >= 500:
		n.ServerErrors++
	case status >= 400:
		n.ClientErrors++
	}
	if latency <= 100*time.Millisecond {
		n.LE100++
	}
	if latency <= 500*time.Millisecond {
		n.LE500++
	}
	if latency <= 2*time.Second {
		n.LE2000++
	}
	if latency <= 10*time.Second {
		n.LE10000++
	}
	c.merge(time.Now().Unix()/300*300, n)
}

func (c *Counter) merge(at int64, n counts) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.windows == nil {
		c.windows = make(map[int64]counts)
	}
	v := c.windows[at]
	v.add(n)
	c.windows[at] = v
}

func (c *Counter) take() map[int64]counts {
	c.mu.Lock()
	defer c.mu.Unlock()
	out := c.windows
	c.windows = nil
	return out
}

// No database access on the request path. Keep the original timestamp across
// transient failures and discard data outside the one-day dashboard window.
func (c *Counter) Flush(ctx context.Context, db *gorm.DB, service string) {
	windows := c.take()
	for bucket, w := range windows {
		if bucket < time.Now().Unix()-86400 {
			continue
		}
		err := db.WithContext(ctx).Exec(`INSERT INTO ops_http_windows
    (bucket,service,requests,client_errors,server_errors,elapsed_ms,le100,le500,le2000,le10000)
    VALUES(?,?,?,?,?,?,?,?,?,?) AS sample ON DUPLICATE KEY UPDATE
    requests=ops_http_windows.requests+sample.requests,client_errors=ops_http_windows.client_errors+sample.client_errors,
    server_errors=ops_http_windows.server_errors+sample.server_errors,elapsed_ms=ops_http_windows.elapsed_ms+sample.elapsed_ms,
    le100=ops_http_windows.le100+sample.le100,le500=ops_http_windows.le500+sample.le500,
    le2000=ops_http_windows.le2000+sample.le2000,le10000=ops_http_windows.le10000+sample.le10000`,
			bucket, service, w.Requests, w.ClientErrors, w.ServerErrors, w.ElapsedMS, w.LE100, w.LE500, w.LE2000, w.LE10000).Error
		if err != nil {
			c.merge(bucket, w)
		}
	}
}

func (c *Counter) Run(ctx context.Context, db *gorm.DB, service string) {
	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			window, cancel := context.WithTimeout(ctx, 3*time.Second)
			c.Flush(window, db, service)
			cancel()
		}
	}
}
