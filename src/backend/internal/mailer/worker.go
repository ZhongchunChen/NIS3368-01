package mailer

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"gorm.io/gorm"
)

type Message struct {
	ID      string
	From    string
	To      string
	ReplyTo string
	Subject string
	Body    string
	HTML    string `json:"HTML,omitempty"`
}
type MailProvider interface {
	Send(context.Context, Message) string
}
type Worker struct {
	DB                              *gorm.DB
	Queue                           *Queue
	Provider                        MailProvider
	Origin, Notify, Support, Domain string
}

func (w *Worker) Sweep(ctx context.Context) error {
	db := w.DB.WithContext(ctx)
	for _, q := range []string{
		`DELETE FROM pending_registrations WHERE expires_at<=NOW() LIMIT 1000`,
		`UPDATE mail_outbox SET status='cancelled',payload_ciphertext=NULL,lease_until=NULL,failure='expired'
 WHERE expires_at<=NOW() AND status IN ('pending','unknown','sending')`,
		`UPDATE mail_outbox SET status='unknown',failure='lease_expired',lease_until=NULL WHERE status='sending' AND lease_until<NOW()`,
		`DELETE FROM account_action_tokens WHERE expires_at<NOW()-INTERVAL 1 DAY LIMIT 1000`,
		`INSERT INTO ops_metrics(day_key,metric,amount) VALUES(CURDATE(),'worker',1) ON DUPLICATE KEY UPDATE amount=amount+1,updated_at=NOW()`,
	} {
		if err := db.Exec(q).Error; err != nil {
			return err
		}
	}
	return nil
}
func (w *Worker) claim(db *gorm.DB) (Job, error) {
	var j Job
	err := db.Transaction(func(tx *gorm.DB) error {
		r := tx.Raw(`SELECT id,user_id,business_key,template_type,recipient_hash,key_version,payload_ciphertext,COALESCE(ticket_id,'') ticket_id,attempts
 FROM mail_outbox WHERE status='pending' AND next_attempt_at<=NOW() ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED`).Scan(&j)
		if r.Error != nil {
			return r.Error
		}
		if r.RowsAffected == 0 {
			return sql.ErrNoRows
		}
		j.Attempts++
		j.ProviderMsgID = fmt.Sprintf("<%s@%s>", Digest("outbound:"+j.BusinessKey), w.Domain)
		return tx.Exec(`UPDATE mail_outbox SET status='sending',attempts=?,lease_until=NOW()+INTERVAL 90 SECOND,provider_msg_id=? WHERE id=?`, j.Attempts, j.ProviderMsgID, j.ID).Error
	})
	return j, err
}
func (w *Worker) deliver(ctx context.Context, j Job) string {
	p, err := w.Queue.Open(j)
	if err != nil {
		return "key_error"
	}
	var allowed, suppressed bool
	if j.UserID == 0 && j.TemplateType == Verify {
		err = w.DB.WithContext(ctx).Raw(`SELECT EXISTS(SELECT 1 FROM pending_registrations WHERE token_digest=? AND BINARY email=? AND expires_at>NOW()),
  EXISTS(SELECT 1 FROM mail_suppressions WHERE email_hash=? AND released_at IS NULL)`, j.BusinessKey, p.To, j.RecipientHash).Row().Scan(&allowed, &suppressed)
	} else {
		err = w.DB.WithContext(ctx).Raw(`SELECT EXISTS(SELECT 1 FROM mail_outbox o JOIN users u ON u.id=o.user_id
 WHERE o.id=? AND o.status='sending' AND o.expires_at>NOW() AND u.deleted_at IS NULL AND u.status=1 AND (o.template_type='change_email' OR BINARY u.email=?)
 AND ((o.template_type='reply' AND u.email_verified_at IS NOT NULL AND EXISTS(SELECT 1 FROM feedback_tickets f WHERE f.id=o.ticket_id AND f.owner_id=u.id))
 OR EXISTS(SELECT 1 FROM account_action_tokens a WHERE a.token_digest=o.business_key AND a.purpose=o.template_type AND a.user_id=u.id AND a.consumed_at IS NULL AND a.expires_at>NOW() AND BINARY a.email_snapshot=?))),
 EXISTS(SELECT 1 FROM mail_suppressions WHERE email_hash=? AND released_at IS NULL)`, j.ID, p.To, p.To, j.RecipientHash).Row().Scan(&allowed, &suppressed)
	}
	if err != nil {
		return "temporary"
	}
	if !allowed {
		return "cancelled"
	}
	if suppressed {
		return "suppressed"
	}
	m := Message{ID: j.ProviderMsgID, From: w.Notify, To: p.To, ReplyTo: w.Support}
	switch j.TemplateType {
	case ChangeEmail:
		m.Subject = "交留 · 确认换绑邮箱"
		m.Body, m.HTML = RenderAction(
			w.Origin,
			"确认换绑邮箱",
			"你正在申请将交留账户的绑定邮箱更改为此地址。确认后将使用新邮箱登录，并自动重新识别校园邮箱认证。",
			"链接 30 分钟内有效，请使用发起申请时的浏览器登录会话打开确认。",
			"确认换绑邮箱",
			w.Origin+"/#change-email/"+p.Text,
		)
	case Verify:
		if j.UserID == 0 {
			m.Subject = "交留 · 确认注册"
			m.Body, m.HTML = RenderAction(
				w.Origin,
				"确认注册交留账号",
				"感谢申请注册交留账号。确认此邮箱后系统才会创建账户，完成后请返回页面手动登录。",
				"链接 30 分钟内有效。如非本人申请，请忽略此邮件。",
				"确认创建账户",
				w.Origin+"/#register-email/"+p.Text,
			)
			break
		}
		m.Subject = "交留 · 验证邮箱"
		m.Body, m.HTML = RenderAction(
			w.Origin,
			"验证你的邮箱",
			"请确认此邮箱属于你本人。验证完成后可使用个人 AI 配额，校园邮箱将自动匹配对应学校认证。",
			"链接 30 分钟内有效。",
			"确认验证邮箱",
			w.Origin+"/#verify-email/"+p.Text,
		)
	case Reset:
		m.Subject = "交留 · 重置密码"
		if token, bound := strings.CutPrefix(p.Text, "session:"); bound {
			m.Body, m.HTML = RenderAction(
				w.Origin,
				"重置账户密码",
				"你正在账户信息页申请重置密码。设置新密码后，所有设备的现有登录会话将立即失效。",
				"链接 15 分钟内有效，请使用发起申请时的浏览器登录会话打开。",
				"前往重置密码",
				w.Origin+"/#account-reset/"+token,
			)
		} else {
			m.Body, m.HTML = RenderAction(
				w.Origin,
				"重置账户密码",
				"我们收到了你的密码重置申请。点击下方按钮为交留账户设置新密码。",
				"链接 15 分钟内有效。设置成功后，所有旧登录会话将自动失效。",
				"设置新密码",
				w.Origin+"/#reset-password/"+p.Text,
			)
		}
	case "reply":
		m.From = w.Support
		m.Subject = "交留 · 反馈回复 " + j.TicketID
		m.Body, m.HTML = RenderNotice(
			w.Origin,
			"反馈工单回复 · "+j.TicketID,
			"你在交留提交的反馈收到一条新回复：",
			p.Text,
			"你也可以登录交留「意见反馈」页面查看完整会话记录。",
		)
	default:
		return "cancelled"
	}
	return w.Provider.Send(ctx, m)
}
func (w *Worker) RunOne(ctx context.Context) error {
	db := w.DB.WithContext(ctx)
	j, err := w.claim(db)
	if err != nil {
		return err
	}
	status := w.deliver(ctx, j)
	if status == "hard_bounce" {
		p, err := w.Queue.Open(j)
		if err != nil {
			return err
		}
		bounce := Event{Kind: status, Address: p.To, MessageID: "smtp:" + j.BusinessKey, InReplyTo: j.ProviderMsgID}
		return db.Transaction(bounce.apply)
	}
	failure := status
	switch status {
	case "sent":
		failure = ""
	case "cancelled", "suppressed", "unknown":
	case "temporary", "key_error":
		status = "pending"
		if j.Attempts >= 6 {
			status = "failed"
		}
	default:
		status = "failed"
	}
	if status == "failed" || status == "unknown" || failure == "key_error" {
		slog.Warn("mail delivery alert", "job_id", j.ID, "status", status, "class", failure)
	}
	return db.Exec(`UPDATE mail_outbox SET status=?,failure=?,lease_until=NULL,
 payload_ciphertext=IF(? IN ('pending','unknown'),payload_ciphertext,NULL),
 next_attempt_at=DATE_ADD(NOW(),INTERVAL ? SECOND) WHERE id=? AND status='sending' AND attempts=?`, status, failure, status, 30<<min(j.Attempts, 8), j.ID, j.Attempts).Error
}
func (w *Worker) Run(ctx context.Context) {
	var next time.Time
	for ctx.Err() == nil {
		if time.Now().After(next) {
			if w.Sweep(ctx) != nil {
				slog.Warn("mail sweep failed")
			}
			next = time.Now().Add(30 * time.Second)
		}
		err := w.RunOne(ctx)
		if err == nil {
			continue
		}
		if !errors.Is(err, sql.ErrNoRows) {
			slog.Warn("mail queue unavailable")
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(time.Second):
		}
	}
}
