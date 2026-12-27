package mailer

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/mail"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/httpguard"
)

var webhookReqIDOK = regexp.MustCompile(`^[A-Za-z0-9._-]{1,128}$`)

// Event is normalized by the trusted mail gateway. Authenticated denotes a
// validated sender at that gateway, never a client-supplied email header.
type Event struct {
	Kind, MessageID, Address, InReplyTo, AutoSubmitted, Precedence, Text string
	EnhancedStatus                                                       string // Optional delivery status code from the gateway, e.g. 5.1.1.
	References                                                           []string
	Authenticated                                                        bool
}
type Webhook struct {
	DB  *gorm.DB
	Key []byte
}

func (h Webhook) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	started := time.Now()
	reqID := strings.TrimSpace(r.Header.Get("X-Request-ID"))
	if !webhookReqIDOK.MatchString(reqID) {
		reqID = Random(16)
	}
	w.Header().Set("X-Request-ID", reqID)
	status := http.StatusNoContent
	kind := "unknown"
	defer func() {
		slog.Info("http request completed", "request_id", reqID, "route", "/receipts", "method", r.Method, "kind", kind, "status", status, "latency_ms", time.Since(started).Milliseconds())
	}()

	if httpguard.Ambiguous(r.Header, "X-Mail-Time", "X-Mail-Signature") {
		status = http.StatusBadRequest
		w.WriteHeader(status)
		return
	}
	stamp := r.Header.Get("X-Mail-Time")
	t, err := strconv.ParseInt(stamp, 10, 64)
	now := time.Now().Unix()
	if len(h.Key) < 32 || err != nil || t < now-300 || t > now+300 {
		status = http.StatusUnauthorized
		w.WriteHeader(status)
		return
	}
	data, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 65536))
	if err != nil {
		status = http.StatusRequestEntityTooLarge
		w.WriteHeader(status)
		return
	}
	mac := hmac.New(sha256.New, h.Key)
	mac.Write([]byte(stamp + "."))
	mac.Write(data)
	sig, err := hex.DecodeString(r.Header.Get("X-Mail-Signature"))
	if err != nil || !hmac.Equal(sig, mac.Sum(nil)) {
		status = http.StatusUnauthorized
		w.WriteHeader(status)
		return
	}
	var e Event
	if json.Unmarshal(data, &e) != nil || !e.valid() {
		status = http.StatusBadRequest
		w.WriteHeader(status)
		return
	}
	kind = e.Kind
	if err := h.DB.WithContext(r.Context()).Transaction(e.apply); err != nil {
		status = http.StatusServiceUnavailable
		w.WriteHeader(status)
		return
	}
	w.WriteHeader(status)
}
func (e Event) valid() bool {
	a, err := mail.ParseAddress(e.Address)
	if err != nil || a.Address != e.Address || len(e.Address) > 128 || len(e.MessageID) < 1 || len(e.MessageID) > 255 || len(e.References) > 32 || len(e.Text) > 16000 {
		return false
	}
	switch e.Kind {
	case "reply", "hard_bounce", "soft_bounce", "complaint", "delivered", "not_sent":
		return true
	}
	return false
}
func (e Event) automatic() bool {
	auto := strings.ToLower(strings.TrimSpace(e.AutoSubmitted))
	switch strings.ToLower(strings.TrimSpace(e.Precedence)) {
	case "bulk", "junk", "list":
		return true
	}
	return auto != "" && auto != "no"
}
func (e Event) apply(tx *gorm.DB) error {
	res := tx.Exec("INSERT INTO inbound_receipts(mailbox,message_id,kind,disposition) VALUES('gateway',?,?,'ignored')", e.MessageID, e.Kind)
	var dup *mysql.MySQLError
	if errors.As(res.Error, &dup) && dup.Number == 1062 {
		return nil
	}
	if res.Error != nil {
		return res.Error
	}
	var rid uint64
	if err := tx.Raw("SELECT LAST_INSERT_ID()").Row().Scan(&rid); err != nil {
		return err
	}
	if e.Kind == "reply" && (e.automatic() || strings.TrimSpace(e.Text) == "") {
		return nil
	}
	if e.Kind == "reply" {
		var ids []string
		if e.Authenticated {
			refs := append(e.References, e.InReplyTo)
			if err := tx.Raw(`SELECT DISTINCT f.id FROM mail_outbox o JOIN feedback_tickets f ON o.ticket_id=f.id AND f.owner_id=o.user_id
 JOIN users u ON u.id=f.owner_id WHERE o.provider_msg_id IN ? AND o.template_type='reply' AND o.status IN ('sent','unknown','sending')
 AND o.recipient_hash=? AND u.status=1 AND u.deleted_at IS NULL AND u.email_verified_at IS NOT NULL AND BINARY u.email=? FOR UPDATE OF f`, refs, AddressHash(e.Address), strings.ToLower(e.Address)).Scan(&ids).Error; err != nil {
				return err
			}
		}
		if len(ids) != 1 {
			return tx.Exec("UPDATE inbound_receipts SET disposition='review',sender=?,body=? WHERE id=?", e.Address, e.Text, rid).Error
		}
		if err := tx.Exec("INSERT INTO feedback_messages(ticket_id,source,body) VALUES(?,'email',?)", ids[0], e.Text).Error; err != nil {
			return err
		}
		if err := tx.Exec("UPDATE feedback_tickets SET status='open',updated_at=NOW() WHERE id=?", ids[0]).Error; err != nil {
			return err
		}
	} else {
		var j Job
		res := tx.Raw("SELECT id,recipient_hash FROM mail_outbox WHERE provider_msg_id=? AND recipient_hash=? FOR UPDATE", e.InReplyTo, AddressHash(e.Address)).Scan(&j)
		if res.Error != nil {
			return res.Error
		}
		if j.ID == 0 {
			return tx.Exec("UPDATE inbound_receipts SET disposition='review',sender=? WHERE id=?", e.Address, rid).Error
		}
		status := "bounced"
		failure := e.Kind
		switch e.Kind {
		case "hard_bounce", "complaint":
			if e.Kind == "hard_bounce" && strings.TrimSpace(e.EnhancedStatus) == "5.1.1" {
				failure = "mailbox_not_found"
				break
			}
			if e.Kind == "complaint" {
				status = "complaint"
			}
			if err := tx.Exec(`INSERT INTO mail_suppressions(email_hash,masked,reason,receipt_id) VALUES(?,?,?,?)
 ON DUPLICATE KEY UPDATE reason=?,receipt_id=?,created_at=NOW(),released_at=NULL,released_by=NULL`, j.RecipientHash, Mask(e.Address), e.Kind, rid, e.Kind, rid).Error; err != nil {
				return err
			}
		case "not_sent":
			status = "pending"
		case "delivered":
			status = "sent"
		}
		if err := tx.Exec(`UPDATE mail_outbox SET status=?,failure=?,lease_until=NULL,payload_ciphertext=IF(?='pending',payload_ciphertext,NULL)
 WHERE id=? AND (status IN ('sending','unknown') OR (status='sent' AND ? IN ('bounced','complaint')))`, status, failure, status, j.ID, status).Error; err != nil {
			return err
		}
	}
	return tx.Exec("UPDATE inbound_receipts SET disposition='processed' WHERE id=?", rid).Error
}
