package mailer

import (
	"fmt"
	"html"
	"strings"
)

// RenderAction produces aligned plain-text and HTML bodies for one-time link emails.
// Plain text always places link on the final line with no trailing text so automated
// verifiers and plain-text mail clients can extract it reliably.
func RenderAction(origin, heading, lead, note, ctaLabel, link string) (string, string) {
	var text strings.Builder
	text.WriteString("交留 · 导师检索与智能匹配\n\n")
	text.WriteString(heading + "\n\n")
	text.WriteString(lead + "\n")
	if note != "" {
		text.WriteString(note + "\n")
	}
	text.WriteString("\n请打开以下链接继续：\n")
	text.WriteString(link)

	content := fmt.Sprintf(
		`<p style="margin:0 0 16px;font-size:15px;line-height:1.7;color:#101820;">%s</p>`+
			`%s`+
			`<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:24px 0 20px;"><tr>`+
			`<td align="center" style="border-radius:6px;background:#075d88;">`+
			`<a href="%s" target="_blank" rel="noopener noreferrer" style="display:inline-block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;border-radius:6px;">%s</a>`+
			`</td></tr></table>`+
			`<p style="margin:0 0 8px;font-size:13px;line-height:1.6;color:#394b5d;">如果按钮无法点击，请复制以下链接到浏览器地址栏打开：</p>`+
			`<p style="margin:0;padding:12px 14px;background:#f3f7fa;border:1px solid #dce5ed;border-radius:6px;font-size:12px;line-height:1.6;color:#094b6c;word-break:break-all;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;">`+
			`<a href="%s" target="_blank" rel="noopener noreferrer" style="color:#075790;text-decoration:underline;">%s</a></p>`,
		html.EscapeString(lead),
		renderCallout(note),
		html.EscapeString(link),
		html.EscapeString(ctaLabel),
		html.EscapeString(link),
		html.EscapeString(link),
	)
	return text.String(), wrapHTML(origin, heading, content, "如非本人操作，请忽略此邮件。此邮件由系统自动发送，请勿直接回复。")
}

// RenderNotice produces aligned plain-text and HTML bodies for informational emails
// such as support ticket replies and delivery tests.
func RenderNotice(origin, heading, lead, body, note string) (string, string) {
	var text strings.Builder
	text.WriteString("交留 · 导师检索与智能匹配\n\n")
	text.WriteString(heading + "\n")
	if lead != "" {
		text.WriteString("\n" + lead + "\n")
	}
	if body != "" {
		text.WriteString("\n" + body + "\n")
	}
	if note != "" {
		text.WriteString("\n" + note)
	}

	var parts strings.Builder
	if lead != "" {
		fmt.Fprintf(&parts, `<p style="margin:0 0 14px;font-size:15px;line-height:1.7;color:#101820;">%s</p>`, html.EscapeString(lead))
	}
	if body != "" {
		fmt.Fprintf(&parts, `<div style="margin:0 0 16px;padding:14px 16px;background:#f7f9fb;border-left:3px solid #075d88;border-radius:0 6px 6px 0;font-size:14px;line-height:1.75;color:#101820;white-space:pre-wrap;word-break:break-word;">%s</div>`, html.EscapeString(body))
	}
	parts.WriteString(renderCallout(note))
	return strings.TrimRight(text.String(), "\n"), wrapHTML(origin, heading, parts.String(), "此邮件由交留发送。")
}

func renderCallout(note string) string {
	if note == "" {
		return ""
	}
	return fmt.Sprintf(
		`<div style="margin:0 0 16px;padding:12px 14px;background:#e9f2f9;border-radius:6px;font-size:13px;line-height:1.65;color:#094b6c;">%s</div>`,
		html.EscapeString(note),
	)
}

func wrapHTML(origin, heading, content, footerNote string) string {
	logoCell := `<td width="34" valign="middle" style="padding-right:10px;">` +
		`<div style="width:32px;height:32px;border-radius:8px;background:#075d88;color:#ffffff;font-size:15px;font-weight:700;line-height:32px;text-align:center;">交</div>` +
		`</td>`
	originClean := strings.TrimRight(origin, "/")
	if originClean != "" {
		logoURL := html.EscapeString(originClean + "/assets/logo.svg")
		logoCell = fmt.Sprintf(
			`<td width="34" valign="middle" style="padding-right:10px;">`+
				`<img src="%s" width="32" height="32" alt="交留" style="display:block;width:32px;height:32px;border-radius:8px;background:#075d88;color:#ffffff;font-size:13px;font-weight:700;line-height:32px;text-align:center;border:0;">`+
				`</td>`,
			logoURL,
		)
	}
	siteLink := "交留 · 导师检索与智能匹配"
	if originClean != "" {
		escaped := html.EscapeString(originClean)
		siteLink = fmt.Sprintf(`<a href="%s" target="_blank" rel="noopener noreferrer" style="color:#075790;text-decoration:none;">%s</a>`, escaped, escaped)
	}
	return fmt.Sprintf(`<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title></head>
<body style="margin:0;padding:0;background:#faf8f7;color:#101820;font-family:'PingFang SC','Microsoft YaHei','Noto Sans CJK SC',-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0" style="background:#faf8f7;padding:28px 14px;">
  <tr><td align="center">
    <table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;background:#ffffff;border:1px solid #cbd3db;border-radius:10px;overflow:hidden;">
      <tr><td style="height:4px;background:#075d88;font-size:0;line-height:0;">&nbsp;</td></tr>
      <tr><td style="padding:24px 28px 18px;border-bottom:1px solid #e6ecf1;">
        <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
          %s
          <td valign="middle">
            <div style="font-size:18px;font-weight:700;line-height:1.2;color:#101820;">交留</div>
            <div style="font-size:12px;line-height:1.4;color:#394b5d;margin-top:2px;">导师检索与智能匹配</div>
          </td>
        </tr></table>
      </td></tr>
      <tr><td style="padding:24px 28px 26px;">
        <h1 style="margin:0 0 14px;font-size:20px;font-weight:700;line-height:1.35;color:#101820;">%s</h1>
        %s
      </td></tr>
      <tr><td style="padding:16px 28px 20px;background:#fcfaf9;border-top:1px solid #e6ecf1;font-size:12px;line-height:1.65;color:#394b5d;">
        <div>%s</div>
        <div style="margin-top:4px;">%s</div>
      </td></tr>
    </table>
  </td></tr>
</table>
</body>
</html>`,
		html.EscapeString(heading+" · 交留"),
		logoCell,
		html.EscapeString(heading),
		content,
		html.EscapeString(footerNote),
		siteLink,
	)
}
