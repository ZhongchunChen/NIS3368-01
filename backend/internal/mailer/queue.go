// Package mailer contains the transactional outbox shared by producers and the worker.
package mailer

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"

	"gorm.io/gorm"
)

var ErrDisabled = errors.New("email delivery disabled")
var ErrLimit = errors.New("mail limit reached")
var ErrInvalid = errors.New("invalid or expired action")

const ChangeEmail = "change_email"
const Verify = "verify_email"
const SessionReset = "session_reset" // API only. Shares expiry, limits and cancellation with Reset.
const Reset = "password_reset"

func Random(n int) string         { b := make([]byte, n); rand.Read(b); return hex.EncodeToString(b) }
func Digest(s string) string      { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }
func AddressHash(s string) string { return Digest(strings.ToLower(strings.TrimSpace(s))) }
func Mask(s string) string {
	i := strings.LastIndexByte(s, '@')
	if i <= 0 {
		return "***"
	}
	return string([]rune(s)[0]) + "***" + s[i:]
}
func Cipher(encoded string) (cipher.AEAD, error) {
	key, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil || len(key) != 32 {
		return nil, errors.New("expected a base64 encoded 32-byte key")
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCMWithRandomNonce(block)
}

type Queue struct {
	Keys    map[string]cipher.AEAD
	Version string
	Budget  int
}

func Load() (*Queue, error) {
	q := &Queue{Keys: map[string]cipher.AEAD{}, Budget: 500}
	if s := os.Getenv("MAIL_DAILY_LIMIT"); s != "" {
		n, err := strconv.Atoi(s)
		if err != nil || n < 1 {
			return nil, errors.New("invalid MAIL_DAILY_LIMIT")
		}
		q.Budget = n
	}
	for _, part := range strings.Split(os.Getenv("MAIL_KEYS"), ",") {
		version, key, _ := strings.Cut(part, ":")
		a, err := Cipher(key)
		if err != nil || version == "" || len(version) > 32 || q.Keys[version] != nil {
			return nil, errors.New("invalid MAIL_KEYS (version:base64,...)")
		}
		if q.Version == "" {
			q.Version = version
		}
		q.Keys[version] = a
	}
	return q, nil
}

type Payload struct{ To, Text string }
type Job struct {
	ID, UserID                                                                    uint64
	BusinessKey, TemplateType, RecipientHash, KeyVersion, TicketID, ProviderMsgID string
	PayloadCiphertext                                                             []byte
	Attempts                                                                      int
}

func (j Job) aad() []byte {
	return []byte(fmt.Sprintf("%s|%s|%s|%s|%d|%s", j.BusinessKey, j.TemplateType, j.RecipientHash, j.KeyVersion, j.UserID, j.TicketID))
}
func (q *Queue) Open(j Job) (Payload, error) {
	var p Payload
	a := q.Keys[j.KeyVersion]
	if a == nil {
		return p, errors.New("missing key")
	}
	raw, err := a.Open(nil, nil, j.PayloadCiphertext, j.aad())
	if err != nil || json.Unmarshal(raw, &p) != nil || AddressHash(p.To) != j.RecipientHash {
		return p, ErrInvalid
	}
	return p, nil
}
func (q *Queue) Enqueue(tx *gorm.DB, uid uint64, to, kind, text, ticket, key string, minutes int) error {
	if err := tx.Exec("INSERT INTO mail_budget(day_key) VALUES(CURDATE()) ON DUPLICATE KEY UPDATE used=used").Error; err != nil {
		return err
	}
	r := tx.Exec("UPDATE mail_budget SET used=used+1 WHERE day_key=CURDATE() AND used<?", q.Budget)
	if r.Error != nil {
		return r.Error
	}
	if r.RowsAffected != 1 {
		return ErrLimit
	}
	j := Job{UserID: uid, RecipientHash: AddressHash(to), BusinessKey: key, TemplateType: kind, KeyVersion: q.Version, TicketID: ticket}
	raw, err := json.Marshal(Payload{to, text})
	if err != nil {
		return err
	}
	data := q.Keys[j.KeyVersion].Seal(nil, nil, raw, j.aad())
	return tx.Exec(`INSERT INTO mail_outbox(user_id,business_key,template_type,recipient_hash,masked,key_version,payload_ciphertext,ticket_id,expires_at)
 VALUES(?,?,?,?,?,?,?,NULLIF(?,''),DATE_ADD(NOW(),INTERVAL ? MINUTE))`, uid, key, kind, j.RecipientHash, Mask(to), q.Version, data, ticket, minutes).Error
}

// Caller owns the users row lock (or just inserted it).
func (q *Queue) Issue(tx *gorm.DB, uid uint64, email, purpose, binding string) error {
	var count int
	var cooling bool
	if err := tx.Raw(`SELECT COUNT(*),COALESCE(MAX(created_at>NOW()-INTERVAL 60 SECOND),0)
 FROM account_action_tokens WHERE user_id=? AND purpose=? AND created_at>=NOW()-INTERVAL 1 DAY`, uid, purpose).Row().Scan(&count, &cooling); err != nil {
		return err
	}
	if count >= 5 || cooling {
		return ErrLimit
	}
	if err := Cancel(tx, uid, purpose); err != nil {
		return err
	}
	token := Random(32)
	// Only the digest includes the session binding. Never deliver the session ID.
	key := Digest(binding + token)
	if purpose == Reset && binding != "" {
		token = "session:" + token
	}
	ttl := 30
	if purpose == Reset {
		ttl = 15
	}
	if err := tx.Exec(`INSERT INTO account_action_tokens(token_digest,user_id,purpose,email_snapshot,expires_at)
 VALUES(?,?,?,?,DATE_ADD(NOW(),INTERVAL ? MINUTE))`, key, uid, purpose, email, ttl).Error; err != nil {
		return err
	}
	return q.Enqueue(tx, uid, email, purpose, token, "", key, ttl)
}
func Cancel(tx *gorm.DB, uid uint64, purpose string) error {
	if err := tx.Exec("UPDATE account_action_tokens SET consumed_at=NOW() WHERE user_id=? AND (?='' OR purpose=?) AND consumed_at IS NULL", uid, purpose, purpose).Error; err != nil {
		return err
	}
	return tx.Exec(`UPDATE mail_outbox SET status='cancelled',payload_ciphertext=NULL,lease_until=NULL WHERE user_id=? AND (?='' OR template_type=?) AND status IN ('pending','sending','unknown')`, uid, purpose, purpose).Error
}
