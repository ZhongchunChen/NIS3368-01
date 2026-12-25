package repository

import (
	"context"
	"database/sql"
	"errors"

	mysqldriver "github.com/go-sql-driver/mysql"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

func (r *UserRepository) RequestAction(ctx context.Context, id, email, purpose string) error {
	if r.Queue == nil {
		return mailer.ErrDisabled
	}
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var u model.User
		query := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("status=1")
		if purpose == mailer.Verify {
			query = query.Where("public_id=? AND email_verified_at IS NULL", id)
		} else if purpose == mailer.Reset {
			query = query.Where("email=? AND BINARY email=?", email, email)
		} else {
			return mailer.ErrInvalid
		}
		if err := query.Take(&u).Error; err != nil {
			return err
		}
		return r.Queue.Issue(tx, u.ID, u.Email, purpose, "")
	})
}

func (r *UserRepository) Confirm(ctx context.Context, token, purpose, hash string) (string, CachedUserAuthState, error) {
	var u model.User
	var state CachedUserAuthState
	key := mailer.Digest(token)
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		// Lock account first for the same lock order as resend and deletion.
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("id=(SELECT user_id FROM account_action_tokens WHERE token_digest=?) AND status=1", key).Take(&u).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return mailer.ErrInvalid
			}
			return err
		}
		var target string
		err := tx.Raw("SELECT email_snapshot FROM account_action_tokens WHERE token_digest=? AND user_id=? AND purpose=? AND consumed_at IS NULL AND expires_at>NOW() FOR UPDATE", key, u.ID, purpose).Row().Scan(&target)
		if errors.Is(err, sql.ErrNoRows) {
			return mailer.ErrInvalid
		}
		if err != nil {
			return err
		}
		if purpose != mailer.ChangeEmail && target != u.Email {
			return mailer.ErrInvalid
		}
		if purpose == mailer.Reset && hash != "" {
			state, err = NewUserRepository(tx).UpdatePasswordAndBumpVersion(ctx, u.PublicID, hash)
			return err
		}
		switch purpose {
		case mailer.ChangeEmail:
			if err := checkEmailChanges(tx, u.ID); err != nil {
				return err
			}
			if err := tx.Exec("INSERT INTO email_changes(user_id) VALUES(?)", u.ID).Error; err != nil {
				return err
			}
			// Invalidate links and pending mail addressed to the previous mailbox.
			if err := mailer.Cancel(tx, u.ID, ""); err != nil {
				return err
			}
		case mailer.Verify:
			if err := mailer.Cancel(tx, u.ID, purpose); err != nil {
				return err
			}
		default:
			return mailer.ErrInvalid
		}
		edu, tier, err := campusTier(tx, target)
		if err != nil {
			return err
		}
		err = tx.Exec("UPDATE users SET email=?, email_verified_at=NOW(), is_edu_verified=?, ai_quota_tier=? WHERE id=?", target, edu, tier, u.ID).Error
		var duplicate *mysqldriver.MySQLError
		if errors.As(err, &duplicate) && duplicate.Number == mysqlErrDuplicateEntry {
			return ErrDuplicateEmail
		}
		state = CachedUserAuthState{Status: u.Status, Role: u.Role, TokenVersion: u.TokenVersion, EmailVerified: true}
		return err
	})
	return u.PublicID, state, err
}

func (r *UserRepository) RequestSessionReset(ctx context.Context, id string, version uint32, binding string) error {
	if r.Queue == nil {
		return mailer.ErrDisabled
	}
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var u model.User
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("public_id=? AND token_version=? AND status=1 AND email_verified_at IS NOT NULL", id, version).Take(&u).Error; err != nil {
			return err
		}
		return r.Queue.Issue(tx, u.ID, u.Email, mailer.Reset, binding)
	})
}
