package repository

import (
	"context"
	"database/sql"
	"errors"
	"strings"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	mysql "github.com/go-sql-driver/mysql"
	"gorm.io/gorm"
)

// User ID zero is reserved for registration mail. No users row exists yet.
func (r *UserRepository) StageRegistration(ctx context.Context, email, hash, nickname string) error {
	if r.Queue == nil {
		return mailer.ErrDisabled
	}
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var taken bool
		if err := tx.Raw("SELECT EXISTS(SELECT 1 FROM users WHERE email=?)", email).Row().Scan(&taken); err != nil {
			return err
		}
		if taken {
			return ErrDuplicateEmail
		}
		token := mailer.Random(32)
		key := mailer.Digest(token)
		if err := tx.Exec(`INSERT INTO pending_registrations(email,token_digest,password_hash,nickname,expires_at)
 VALUES(?,?,?,?,NOW()+INTERVAL 30 MINUTE) ON DUPLICATE KEY UPDATE email=email`, email, key, hash, nickname).Error; err != nil {
			return err
		}
		var old string
		var cooling bool
		if err := tx.Raw("SELECT token_digest,created_at>NOW()-INTERVAL 60 SECOND FROM pending_registrations WHERE email=? FOR UPDATE", email).Row().Scan(&old, &cooling); err != nil {
			return err
		}
		if old != key {
			if cooling {
				return mailer.ErrLimit
			}
			if err := tx.Exec("UPDATE pending_registrations SET email=?,token_digest=?,password_hash=?,nickname=?,created_at=NOW(),expires_at=NOW()+INTERVAL 30 MINUTE WHERE email=?", email, key, hash, nickname, email).Error; err != nil {
				return err
			}
		}
		var count int
		if err := tx.Raw("SELECT COUNT(*) FROM mail_outbox WHERE user_id=0 AND recipient_hash=? AND created_at>NOW()-INTERVAL 1 DAY", mailer.AddressHash(email)).Row().Scan(&count); err != nil {
			return err
		}
		if count >= 5 {
			return mailer.ErrLimit
		}
		return r.Queue.Enqueue(tx, 0, email, mailer.Verify, token, "", key, 30)
	})
}

func (r *UserRepository) ConfirmRegistration(ctx context.Context, token, id string) error {
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		key := mailer.Digest(token)
		u := model.User{PublicID: id}
		err := tx.Raw("SELECT email,password_hash,nickname,NOW() FROM pending_registrations WHERE token_digest=? AND expires_at>NOW() FOR UPDATE", key).Row().Scan(&u.Email, &u.PasswordHash, &u.Nickname, &u.EmailVerifiedAt)
		if errors.Is(err, sql.ErrNoRows) {
			return mailer.ErrInvalid
		}
		if err != nil {
			return err
		}
		edu, tier, err := campusTier(tx, u.Email)
		if err != nil {
			return err
		}
		u.IsEduVerified, u.AIQuotaTier = edu, tier
		err = tx.Create(&u).Error
		var duplicate *mysql.MySQLError
		if errors.As(err, &duplicate) && duplicate.Number == mysqlErrDuplicateEntry {
			return ErrDuplicateEmail
		}
		if err != nil {
			return err
		}
		return tx.Exec("DELETE FROM pending_registrations WHERE token_digest=?", key).Error
	})
}

func campusTier(tx *gorm.DB, email string) (bool, uint8, error) {
	domain := email[strings.LastIndexByte(email, '@')+1:]
	var edu bool
	err := tx.Raw("SELECT EXISTS(SELECT 1 FROM campus_domains WHERE BINARY domain=?)", domain).Row().Scan(&edu)
	if edu {
		return true, model.AIQuotaTierEduVerified, err
	}
	return false, model.AIQuotaTierBasic, err
}
