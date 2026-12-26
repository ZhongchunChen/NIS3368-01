package repository

import (
	"context"
	"errors"
	"fmt"
	"time"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

const mysqlErrDuplicateEntry = 1062

// ErrDuplicateEmail is returned when inserting a user violates uk_email.
var ErrDuplicateEmail = errors.New("email already exists")

// UserRepository provides MySQL persistence for the `users` table.
type UserRepository struct {
	db    *gorm.DB
	Queue *mailer.Queue
}

func NewUserRepository(db *gorm.DB) *UserRepository {
	return &UserRepository{db: db}
}

const userWithSchool = `users.*, (SELECT school FROM campus_domains
 WHERE users.email_verified_at IS NOT NULL AND users.is_edu_verified=1
 AND BINARY domain=LOWER(SUBSTRING_INDEX(users.email,'@',-1))) AS campus_school,
 (SELECT DATE_ADD(MAX(changed_at), INTERVAL 30 DAY) FROM email_changes
  WHERE email_changes.user_id=users.id AND email_changes.changed_at>NOW()-INTERVAL 30 DAY) AS email_change_available_at`

func (r *UserRepository) GetActiveUserByEmail(ctx context.Context, email string) (*model.User, error) {
	var user model.User
	err := r.db.WithContext(ctx).
		Select(userWithSchool).
		Where("email = ?", email).
		Take(&user).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("get user by email: %w", err)
	}
	return &user, nil
}

func (r *UserRepository) GetActiveUserByPublicID(ctx context.Context, publicID string) (*model.User, error) {
	var user model.User
	err := r.db.WithContext(ctx).
		Select(userWithSchool).
		Where("public_id = ?", publicID).
		Take(&user).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("get user by public_id: %w", err)
	}
	return &user, nil
}

func (r *UserRepository) UpdateLastLogin(ctx context.Context, publicID string, loginAt time.Time, loginIP string) error {
	res := r.db.WithContext(ctx).
		Model(&model.User{}).
		Where("public_id = ?", publicID).
		Updates(map[string]any{
			"last_login_at": loginAt,
			"last_login_ip": loginIP,
		})
	if res.Error != nil {
		return fmt.Errorf("update last login: %w", res.Error)
	}
	return nil
}

// UpdatePasswordAndBumpVersion atomically replaces password_hash and increments
// token_version within a transaction, returning the authoritative post-update state.
func (r *UserRepository) UpdatePasswordAndBumpVersion(ctx context.Context, publicID, newPasswordHash string) (CachedUserAuthState, error) {
	var state CachedUserAuthState
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var user model.User
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("public_id = ?", publicID).Take(&user).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return ErrNotFound
			}
			return fmt.Errorf("load user for password update: %w", err)
		}

		for _, purpose := range []string{mailer.ChangeEmail, mailer.Reset} {
			if err := mailer.Cancel(tx, user.ID, purpose); err != nil {
				return err
			}
		}
		res := tx.Model(&model.User{}).
			Where("id = ?", user.ID).
			Updates(map[string]any{
				"password_hash": newPasswordHash,
				"token_version": gorm.Expr("token_version + 1"),
			})
		if res.Error != nil {
			return fmt.Errorf("update password_hash and token_version: %w", res.Error)
		}

		state = CachedUserAuthState{
			EmailVerified: user.EmailVerifiedAt != nil,
			Status:        user.Status,
			TokenVersion:  user.TokenVersion + 1,
			Role:          user.Role,
		}
		return nil
	})
	if err != nil {
		return CachedUserAuthState{}, err
	}
	return state, nil
}

// SoftDeleteAndRewriteEmail transactionally sets deleted_at, bumps token_version,
// and rewrites email within VARCHAR(128) so the original email can be re-registered
// without violating uk_email (per docs/jiaoliu_agent.md).
func (r *UserRepository) SoftDeleteAndRewriteEmail(ctx context.Context, publicID string, now time.Time) (uint32, error) {
	var newVersion uint32
	err := r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var user model.User
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("public_id = ?", publicID).Take(&user).Error; err != nil {
			if errors.Is(err, gorm.ErrRecordNotFound) {
				return ErrNotFound
			}
			return fmt.Errorf("load user for soft delete: %w", err)
		}

		if err := mailer.Cancel(tx, user.ID, ""); err != nil {
			return err
		}
		if err := tx.Exec("UPDATE feedback_tickets SET owner_id=NULL WHERE owner_id=?", user.ID).Error; err != nil {
			return err
		}
		// Format: del.<unix>.<36-char-uuid>@deleted.invalid (~67 chars <= VARCHAR(128))
		rewrittenEmail := fmt.Sprintf("del.%d.%s@deleted.invalid", now.Unix(), user.PublicID)
		if len(rewrittenEmail) > 128 {
			rewrittenEmail = rewrittenEmail[:128]
		}

		res := tx.Model(&model.User{}).
			Where("id = ?", user.ID).
			Updates(map[string]any{
				"email":         rewrittenEmail,
				"deleted_at":    now,
				"token_version": gorm.Expr("token_version + 1"),
			})
		if res.Error != nil {
			return fmt.Errorf("soft delete and rewrite email: %w", res.Error)
		}
		newVersion = user.TokenVersion + 1
		return nil
	})
	if err != nil {
		return 0, err
	}
	return newVersion, nil
}

var ErrEmailChangeLimit = errors.New("email change limit reached")

func (r *UserRepository) SetNickname(ctx context.Context, id string, version uint32, nickname string) error {
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var user model.User
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("public_id=? AND status=1 AND token_version=?", id, version).Take(&user).Error; err != nil {
			return err
		}
		return tx.Model(&user).Update("nickname", nickname).Error
	})
}

func checkEmailChanges(tx *gorm.DB, uid uint64) error {
	var count int
	if err := tx.Raw("SELECT COUNT(*) FROM email_changes WHERE user_id=? AND changed_at>NOW()-INTERVAL 30 DAY", uid).Row().Scan(&count); err != nil {
		return err
	}
	if count >= 1 {
		return ErrEmailChangeLimit
	}
	return nil
}

// The password was checked against this token version. Keep the current
// address and all its privileges until the new mailbox confirms ownership.
func (r *UserRepository) ChangeEmail(ctx context.Context, id string, version uint32, email, binding string) error {
	if r.Queue == nil {
		return mailer.ErrDisabled
	}
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var u model.User
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("public_id=? AND status=1 AND token_version=?", id, version).Take(&u).Error; err != nil {
			return err
		}
		if err := checkEmailChanges(tx, u.ID); err != nil {
			return err
		}
		var taken bool
		if err := tx.Raw("SELECT EXISTS(SELECT 1 FROM users WHERE email=?)", email).Row().Scan(&taken); err != nil {
			return err
		}
		if taken {
			return ErrDuplicateEmail
		}
		return r.Queue.Issue(tx, u.ID, email, mailer.ChangeEmail, binding)
	})
}
