package mailer

import (
	"bytes"
	"encoding/base64"
	"io"
	"mime"
	"mime/multipart"
	"net/mail"
	"strings"
	"testing"
	"time"
)

func TestRenderActionLayoutAndLinkExtraction(t *testing.T) {
	token := strings.Repeat("a", 64)
	link := "https://app.example.org/#register-email/" + token
	text, htmlBody := RenderAction(
		"https://app.example.org",
		"确认注册交留账号",
		"感谢申请注册交留账号。",
		"链接 30 分钟内有效。",
		"确认创建账户",
		link,
	)

	// Automated tests expect the exact action link on the final line with no trailing text.
	lines := strings.Split(strings.TrimSpace(text), "\n")
	if got := lines[len(lines)-1]; got != link {
		t.Fatalf("last line of plain text = %q, want %q", got, link)
	}
	_, extracted, ok := strings.Cut(text, "#register-email/")
	if !ok || extracted != token {
		t.Fatalf("extracted token = %q (ok=%v), want 64-char token", extracted, ok)
	}

	for _, want := range []string{
		`src="https://app.example.org/assets/logo.svg"`,
		`href="` + link + `"`,
		"确认创建账户",
		"链接 30 分钟内有效。",
		"交留",
	} {
		if !strings.Contains(htmlBody, want) {
			t.Errorf("HTML body missing %q", want)
		}
	}
}

func TestRenderNoticeEscapesHTML(t *testing.T) {
	text, htmlBody := RenderNotice(
		"https://app.example.org",
		"反馈工单回复 · T-1",
		"收到新回复：",
		`<script>alert("xss")</script><img src=x>`,
		"",
	)
	if !strings.Contains(text, `<script>alert("xss")</script>`) {
		t.Fatal("plain text should preserve raw reply body")
	}
	if strings.Contains(htmlBody, "<script>") || strings.Contains(htmlBody, "<img src=x>") {
		t.Fatalf("unescaped HTML found in email: %s", htmlBody)
	}
	if !strings.Contains(htmlBody, "&lt;script&gt;alert(&#34;xss&#34;)&lt;/script&gt;") {
		t.Fatalf("escaped reply missing from HTML body")
	}
}

func TestFormatMIMEMultipartAlternative(t *testing.T) {
	text, htmlBody := RenderAction(
		"https://app.example.org",
		"验证你的邮箱",
		"请确认此邮箱。",
		"30 分钟内有效。",
		"确认验证邮箱",
		"https://app.example.org/#verify-email/"+strings.Repeat("b", 64),
	)
	raw := formatMIME(Message{
		ID:      "<test@example.org>",
		From:    "notify@example.org",
		To:      "user@example.org",
		ReplyTo: "support@example.org",
		Subject: "交留 · 验证邮箱",
		Body:    text,
		HTML:    htmlBody,
	}, time.Date(2026, 12, 24, 19, 0, 0, 0, time.UTC))

	msg, err := mail.ReadMessage(bytes.NewReader(raw))
	if err != nil {
		t.Fatalf("parse MIME message: %v", err)
	}
	mediaType, params, err := mime.ParseMediaType(msg.Header.Get("Content-Type"))
	if err != nil || mediaType != "multipart/alternative" || params["boundary"] == "" {
		t.Fatalf("unexpected Content-Type: %q (%v)", msg.Header.Get("Content-Type"), err)
	}

	mr := multipart.NewReader(msg.Body, params["boundary"])
	parts := map[string]string{}
	for {
		p, err := mr.NextPart()
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatalf("read part: %v", err)
		}
		ct, _, _ := mime.ParseMediaType(p.Header.Get("Content-Type"))
		decoded, err := io.ReadAll(base64.NewDecoder(base64.StdEncoding, p))
		if err != nil {
			t.Fatalf("decode part %s: %v", ct, err)
		}
		parts[ct] = string(decoded)
	}
	if parts["text/plain"] != text {
		t.Errorf("text/plain mismatch")
	}
	if parts["text/html"] != htmlBody {
		t.Errorf("text/html mismatch")
	}
}
