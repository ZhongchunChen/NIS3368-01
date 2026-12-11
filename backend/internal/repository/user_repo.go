package repository

import (
	"context"
	"errors"
	"fmt"
	"time"

	mysqldriver "github.com/go-sql-driver/mysql"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

const mysqlErrDuplicateEntry = 1062

// ErrDuplicateEmail is returned when inserting a user violates uk_email.
var ErrDuplicateEmail = errors.New("email already exists")

// UserRepository provides MySQL persistence for the `users` table.
type UserRepository struct {
	db *gorm.DB
}

func NewUserRepository(db *gorm.DB) *UserRepository {
	return &UserRepository{db: db}
}

func (r *UserRepository) CreateUser(ctx context.Context, user *model.User) error {
	if err := r.db.WithContext(ctx).Create(user).Error; err != nil {
		var mysqlErr *mysqldriver.MySQLError
		if errors.As(err, &mysqlErr) && mysqlErr.Number == mysqlErrDuplicateEntry {
			return ErrDuplicateEmail
		}
		return fmt.Errorf("create user: %w", err)
	}
	return nil
}

func (r *UserRepository) GetActiveUserByEmail(ctx context.Context, email string) (*model.User, error) {
	var user model.User
	err := r.db.WithContext(ctx).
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
