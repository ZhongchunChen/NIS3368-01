package mailer

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log"
	"strings"
	"time"

	"gorm.io/gorm"
)

type Message struct{ ID, From, To, ReplyTo, Subject, Body string }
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
		`INSERT INTO ops_metrics(day_key,metric,amount) VALUES(CURDATE(),'worker',1) ON DUPLICATE KEY UPDATE amount=amount+1`,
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
		m.Body = "请在 30 分钟内使用发起申请时的登录会话确认换绑。确认后将使用此邮箱登录。如果不是你本人操作，请忽略此邮件。\n" + w.Origin + "/#change-email/" + p.Text
	case Verify:
		if j.UserID == 0 {
			m.Subject = "交留 · 确认注册"
			m.Body = "请在 30 分钟内确认注册。确认后才会创建账户。如非本人申请，请勿确认。\n" + w.Origin + "/#register-email/" + p.Text
			break
		}
		m.Subject = "交留 · 验证邮箱"
		m.Body = "请在 30 分钟内打开链接并确认邮箱：\n" + w.Origin + "/#verify-email/" + p.Text
	case Reset:
		m.Subject = "交留 · 重置密码"
		if token, bound := strings.CutPrefix(p.Text, "session:"); bound {
			m.Body = "请在 15 分钟内使用发起申请时的登录会话重置密码。\n" + w.Origin + "/#account-reset/" + token
		} else {
			m.Body = "请在 15 分钟内打开链接并设置新密码：\n" + w.Origin + "/#reset-password/" + p.Text
		}
	case "reply":
		m.From = w.Support
		m.Subject = "交留 · 反馈回复 " + j.TicketID
		m.Body = p.Text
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
		log.Printf("mail alert job=%d class=%s", j.ID, failure)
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
				log.Print("mail sweep failed")
			}
			next = time.Now().Add(30 * time.Second)
		}
		err := w.RunOne(ctx)
		if err == nil {
			continue
		}
		if !errors.Is(err, sql.ErrNoRows) {
			log.Print("mail queue unavailable")
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(time.Second):
		}
	}
}
