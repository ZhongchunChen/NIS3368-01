package main

import (
	"context"
	"log"
	"net"
	"net/http"
	"net/mail"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/private"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

func address(key string) string {
	s := private.Required(key)
	a, err := mail.ParseAddress(s)
	if err != nil || a.Address != s || strings.ContainsAny(s, "\r\n") {
		log.Fatal("invalid sender")
	}
	return s
}
func provider() mailer.MailProvider {
	if os.Getenv("MAIL_LIVE") != "true" {
		if !private.Local() {
			log.Fatal("real delivery disabled")
		}
		addr := os.Getenv("MAILPIT_ADDR")
		if addr == "" {
			addr = "mailpit:1025"
		} else if host, _, err := net.SplitHostPort(addr); err != nil || !net.ParseIP(host).IsLoopback() {
			log.Fatal("MAILPIT_ADDR must be loopback")
		}
		return mailer.SMTP{Addr: addr, Local: true}
	}
	if endpoint := os.Getenv("MAIL_API_URL"); endpoint != "" {
		u, err := url.Parse(endpoint)
		if err != nil || u.Scheme != "https" || u.Host == "" || u.User != nil {
			log.Fatal("invalid mail api")
		}
		return mailer.HTTPS{URL: endpoint, Token: private.Required("MAIL_API_TOKEN")}
	}
	return mailer.SMTP{Addr: private.Required("SMTP_ADDR"), Username: private.Required("SMTP_USER"), Password: private.Required("SMTP_PASSWORD")}
}
func main() {
	telemetry.ConfigureLogs("mail-worker")
	if len(os.Args) > 1 {
		if len(os.Args) != 2 || os.Args[1] != "test-send" {
			log.Fatal("usage: mail-worker [test-send]")
		}
		// A one-off delivery must never claim pending application mail.
		from := address("MAIL_NOTIFY")
		origin := ""
		if os.Getenv("APP_PUBLIC_ORIGIN") != "" {
			origin = private.Origin("APP_PUBLIC_ORIGIN").String()
		}
		text, htmlBody := mailer.RenderNotice(
			origin,
			"邮件投递测试",
			"这是一封来自交留的邮件投递测试，说明发信通道已连通，无需任何操作。",
			"",
			"你可以在邮件客户端中检查本封邮件的排版显示以及 SPF / DKIM / DMARC 校验结果。",
		)
		msg := mailer.Message{
			ID:      "<" + mailer.Random(16) + from[strings.LastIndexByte(from, '@'):] + ">",
			From:    from,
			ReplyTo: address("MAIL_SUPPORT"),
			To:      address("MAIL_TEST_TO"),
			Subject: "交留 · 邮件投递测试",
			Body:    text,
			HTML:    htmlBody,
		}
		if status := provider().Send(context.Background(), msg); status != "sent" {
			log.Fatalf("test delivery: %s", status)
		}
		log.Print("test message accepted by mail provider")
		return
	}

	q, err := mailer.Load()
	if err != nil {
		log.Fatal(err)
	}
	w := mailer.Worker{DB: private.DB("MAIL_DSN"), Queue: q, Provider: provider(), Origin: private.Origin("APP_PUBLIC_ORIGIN").String(), Notify: address("MAIL_NOTIFY"), Support: address("MAIL_SUPPORT")}
	w.Domain = w.Notify[strings.LastIndexByte(w.Notify, '@')+1:]
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if key := os.Getenv("MAIL_WEBHOOK_SECRET"); key != "" {
		if len(key) < 32 {
			log.Fatal("short webhook secret")
		}
		mux := http.NewServeMux()
		mux.Handle("POST /receipts", mailer.Webhook{DB: w.DB, Key: []byte(key)})
		srv := http.Server{Addr: ":8090", Handler: mux, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 8192}
		go func() {
			if srv.ListenAndServe() != http.ErrServerClosed {
				log.Fatal("receipt listener failed")
			}
		}()
		defer srv.Close()
	}
	w.Run(ctx)
}
