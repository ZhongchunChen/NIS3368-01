package mailer

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"mime"
	"net"
	"net/http"
	"net/smtp"
	"net/textproto"
	"strings"
	"time"
)

// HTTPS is an adapter contract: the relay preserves Message-ID and deduplicates
// by Idempotency-Key. A timeout is ambiguous and requires a signed receipt.
type HTTPS struct{ URL, Token string }

func (h HTTPS) Send(ctx context.Context, m Message) string {
	data, _ := json.Marshal(m)
	req, err := http.NewRequestWithContext(ctx, "POST", h.URL, bytes.NewReader(data))
	if err != nil {
		return "configuration"
	}
	req.Header.Set("Authorization", "Bearer "+h.Token)
	req.Header.Set("Idempotency-Key", Digest(m.ID))
	req.Header.Set("Content-Type", "application/json")
	client := http.Client{Timeout: 20 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	res, err := client.Do(req)
	if err != nil {
		return "unknown"
	}
	defer res.Body.Close()
	switch {
	case res.StatusCode/100 == 2:
		return "sent"
	case res.StatusCode == 429 || res.StatusCode >= 500:
		return "temporary"
	case res.StatusCode == 408:
		return "unknown"
	default:
		return "rejected"
	}
}

type SMTP struct {
	Addr, Username, Password string
	Local                    bool
}

func smtpFailure(err error, submitted bool) string {
	var e *textproto.Error
	if errors.As(err, &e) {
		if e.Code/100 == 4 {
			return "temporary"
		}
		return "rejected"
	}
	if submitted {
		return "unknown"
	}
	return "temporary"
}
func (s SMTP) Send(ctx context.Context, m Message) string {
	host, _, err := net.SplitHostPort(s.Addr)
	if err != nil {
		return "configuration"
	}
	d := net.Dialer{Timeout: 8 * time.Second}
	conn, err := d.DialContext(ctx, "tcp", s.Addr)
	if err != nil {
		return "temporary"
	}
	defer conn.Close()
	conn.SetDeadline(time.Now().Add(20 * time.Second))
	if !s.Local {
		conn = tls.Client(conn, &tls.Config{ServerName: host, MinVersion: tls.VersionTLS12})
	}
	c, err := smtp.NewClient(conn, host)
	if err != nil {
		return smtpFailure(err, false)
	}
	defer c.Close()
	if !s.Local && s.Username != "" {
		if err = c.Auth(smtp.PlainAuth("", s.Username, s.Password, host)); err != nil {
			return smtpFailure(err, false)
		}
	}
	if err = c.Mail(m.From); err != nil {
		return smtpFailure(err, false)
	}
	if err = c.Rcpt(m.To); err != nil {
		// Only an explicit bad destination mailbox status should suppress a
		// recipient. Sender policy and other 550 responses may be unrelated.
		var rejection *textproto.Error
		if errors.As(err, &rejection) && rejection.Code/100 == 5 && strings.HasPrefix(rejection.Msg, "5.1.1 ") {
			return "hard_bounce"
		}
		return smtpFailure(err, false)
	}
	body, err := c.Data()
	if err != nil {
		return smtpFailure(err, false)
	}
	if _, err = body.Write(formatMIME(m, time.Now())); err != nil {
		return smtpFailure(err, false)
	}
	if err = body.Close(); err != nil {
		return smtpFailure(err, true)
	}
	return "sent"
}

func formatMIME(m Message, now time.Time) []byte {
	var b strings.Builder
	writeBase64 := func(raw string) {
		for data := base64.StdEncoding.EncodeToString([]byte(raw)); len(data) > 0; {
			n := min(76, len(data))
			b.WriteString(data[:n] + "\r\n")
			data = data[n:]
		}
	}
	fmt.Fprintf(&b, "From: %s\r\nTo: %s\r\nReply-To: %s\r\nMessage-ID: %s\r\nDate: %s\r\nSubject: %s\r\nAuto-Submitted: auto-generated\r\nMIME-Version: 1.0\r\n",
		m.From, m.To, m.ReplyTo, m.ID, now.Format(time.RFC1123Z), mime.BEncoding.Encode("UTF-8", m.Subject))
	if m.HTML == "" {
		b.WriteString("Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n")
		writeBase64(m.Body)
		return []byte(b.String())
	}
	boundary := "jl-" + Random(16)
	fmt.Fprintf(&b, "Content-Type: multipart/alternative; boundary=%q\r\n\r\n", boundary)
	fmt.Fprintf(&b, "--%s\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n", boundary)
	writeBase64(m.Body)
	fmt.Fprintf(&b, "\r\n--%s\r\nContent-Type: text/html; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n", boundary)
	writeBase64(m.HTML)
	fmt.Fprintf(&b, "\r\n--%s--\r\n", boundary)
	return []byte(b.String())
}
