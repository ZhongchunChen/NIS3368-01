package repository

import (
	"context"
	"errors"
	"strings"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

func (r *UserRepository) RequestAction(ctx context.Context, id, email, purpose string) error {
	if r.Queue == nil {
		return mailer.ErrInvalid
	}
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var u model.User
		query := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("status=1")
		if purpose == mailer.Verify {
			query = query.Where("public_id=? AND email_verified_at IS NULL", id)
		} else {
			query = query.Where("email=? AND BINARY email=?", email, email)
		}
		if err := query.Take(&u).Error; err != nil {
			return err
		}
		return r.Queue.Issue(tx, u.ID, u.Email, purpose)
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
		res := tx.Exec(`UPDATE account_action_tokens SET consumed_at=NOW() WHERE token_digest=? AND user_id=? AND purpose=? AND BINARY email_snapshot=? AND consumed_at IS NULL AND expires_at>NOW()`, key, u.ID, purpose, u.Email)
		if res.Error != nil {
			return res.Error
		}
		if res.RowsAffected != 1 {
			return mailer.ErrInvalid
		}
		if err := mailer.Cancel(tx, u.ID, purpose); err != nil {
			return err
		}
		if purpose == mailer.Reset && hash != "" {
			var err error
			state, err = NewUserRepository(tx).UpdatePasswordAndBumpVersion(ctx, u.PublicID, hash)
			return err
		}
		if purpose != mailer.Verify {
			return mailer.ErrInvalid
		}
		domain := u.Email[strings.LastIndexByte(u.Email, '@')+1:]
		var edu bool
		if err := tx.Raw("SELECT EXISTS(SELECT 1 FROM campus_domains WHERE BINARY domain=?)", domain).Row().Scan(&edu); err != nil {
			return err
		}
		tier := model.AIQuotaTierBasic
		if edu {
			tier = model.AIQuotaTierEduVerified
		}
		return tx.Exec("UPDATE users SET email_verified_at=NOW(), is_edu_verified=?, ai_quota_tier=? WHERE id=?", edu, tier, u.ID).Error
	})
	return u.PublicID, state, err
}
