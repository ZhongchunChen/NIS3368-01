package model

import (
	"time"

	"gorm.io/gorm"
)

const (
	UserRoleStudent        uint8 = 1
	UserRoleVerifiedMentor uint8 = 2
	UserRoleAdmin          uint8 = 9

	UserStatusActive  uint8 = 1
	UserStatusBlocked uint8 = 2

	AIQuotaTierBasic       uint8 = 1
	AIQuotaTierEduVerified uint8 = 2
)

// User maps to the `users` table in database/schema.sql.
// Internal ID and PasswordHash are strictly excluded from JSON serialization.
type User struct {
	ID                     uint64         `gorm:"column:id;primaryKey;autoIncrement" json:"-"`
	PublicID               string         `gorm:"column:public_id;type:char(36);not null;uniqueIndex:uk_public_id" json:"public_id"`
	Email                  string         `gorm:"column:email;type:varchar(128);not null;uniqueIndex:uk_email" json:"email"`
	PasswordHash           string         `gorm:"column:password_hash;type:varchar(255);not null" json:"-"`
	Nickname               string         `gorm:"column:nickname;type:varchar(64);not null;default:''" json:"nickname"`
	AvatarURL              string         `gorm:"column:avatar_url;type:varchar(512);not null;default:''" json:"avatar_url"`
	EmailVerifiedAt        *time.Time     `json:"email_verified_at"`
	CampusSchool           string         `gorm:"->;-:migration" json:"-"`
	EmailChangeAvailableAt *time.Time     `gorm:"->;-:migration" json:"-"`
	IsEduVerified          bool           `gorm:"column:is_edu_verified;not null;default:0" json:"is_edu_verified"`
	Role                   uint8          `gorm:"column:role;not null;default:1" json:"role"`
	Status                 uint8          `gorm:"column:status;not null;default:1;index:idx_status" json:"status"`
	AIQuotaTier            uint8          `gorm:"column:ai_quota_tier;not null;default:1" json:"ai_quota_tier"`
	TokenVersion           uint32         `gorm:"column:token_version;not null;default:1" json:"-"`
	LastLoginAt            *time.Time     `gorm:"column:last_login_at" json:"last_login_at"`
	LastLoginIP            string         `gorm:"column:last_login_ip;type:varchar(45);not null;default:''" json:"-"`
	CreatedAt              time.Time      `gorm:"column:created_at;not null" json:"created_at"`
	UpdatedAt              time.Time      `gorm:"column:updated_at;not null" json:"updated_at"`
	DeletedAt              gorm.DeletedAt `gorm:"column:deleted_at;index:idx_deleted_at" json:"-"`
}

func (User) TableName() string {
	return "users"
}
