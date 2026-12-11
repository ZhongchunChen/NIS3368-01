package service

import (
	"context"
	"errors"
	"fmt"
	"net/mail"
	"strings"
	"time"
	"unicode"

	"golang.org/x/crypto/bcrypt"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

const (
	minPasswordBytes = 8
	maxPasswordBytes = 72 // bcrypt maximum input length
	maxEmailLen      = 128
	maxIPLen         = 45
)

var (
	ErrEmailAlreadyExists = errors.New("email is already registered")
	ErrInvalidCredentials = errors.New("invalid email or password")
	ErrAccountBlocked     = errors.New("account is frozen or blocked")
	ErrInvalidEmail       = errors.New("invalid email address")
	ErrWeakPassword       = errors.New("password must be between 8 and 72 bytes")
)

// dummyBcryptHash is compared when an email does not exist to keep login timing uniform.
var dummyBcryptHash = []byte("$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy")

// UserStore defines the persistence contract needed by AuthService.
type UserStore interface {
	CreateUser(ctx context.Context, user *model.User) error
	GetActiveUserByEmail(ctx context.Context, email string) (*model.User, error)
	GetActiveUserByPublicID(ctx context.Context, publicID string) (*model.User, error)
	UpdateLastLogin(ctx context.Context, publicID string, loginAt time.Time, loginIP string) error
}

type RegisterInput struct {
	Email    string
	Password string
	Nickname string
	ClientIP string
}

type LoginInput struct {
	Email    string
	Password string
	ClientIP string
}

// UserProfileDTO is the public representation of a user account.
// Internal `id`, `password_hash`, `token_version`, `last_login_ip`, and `deleted_at` are never exposed.
type UserProfileDTO struct {
	PublicID      string `json:"publicId"`
	Email         string `json:"email"`
	Nickname      string `json:"nickname"`
	AvatarURL     string `json:"avatarUrl"`
	IsEduVerified bool   `json:"isEduVerified"`
	Role          uint8  `json:"role"`
	Status        uint8  `json:"status"`
	AIQuotaTier   uint8  `json:"aiQuotaTier"`
	LastLoginAt   string `json:"lastLoginAt,omitempty"`
	CreatedAt     string `json:"createdAt"`
}

// AuthResultDTO is returned on successful registration or login.
type AuthResultDTO struct {
	AccessToken string         `json:"accessToken"`
	TokenType   string         `json:"tokenType"`
	ExpiresIn   int64          `json:"expiresIn"`
	User        UserProfileDTO `json:"user"`
}

// AuthService manages account registration, login, and role-aware JWT issuance.
type AuthService struct {
	users      UserStore
	jwt        *JWTManager
	loc        *time.Location
	bcryptCost int
}

func NewAuthService(users UserStore, jwt *JWTManager, loc *time.Location) *AuthService {
	if loc == nil {
		loc = time.UTC
	}
	return &AuthService{
		users:      users,
		jwt:        jwt,
		loc:        loc,
		bcryptCost: bcrypt.DefaultCost,
	}
}

// Register creates a new active student account with UUIDv4 public_id and bcrypt hash.
func (s *AuthService) Register(ctx context.Context, input RegisterInput) (AuthResultDTO, error) {
	email, err := normalizeAndValidateEmail(input.Email)
	if err != nil {
		return AuthResultDTO{}, err
	}
	if len(input.Password) < minPasswordBytes || len(input.Password) > maxPasswordBytes {
		return AuthResultDTO{}, ErrWeakPassword
	}

	hash, err := bcrypt.GenerateFromPassword([]byte(input.Password), s.bcryptCost)
	if err != nil {
		return AuthResultDTO{}, fmt.Errorf("hash password: %w", err)
	}
	publicID, err := newUUIDv4()
	if err != nil {
		return AuthResultDTO{}, fmt.Errorf("generate public_id: %w", err)
	}

	now := time.Now().In(s.loc)
	loginIP := truncateIP(input.ClientIP)
	user := &model.User{
		PublicID:      publicID,
		Email:         email,
		PasswordHash:  string(hash),
		Nickname:      model.CleanText(input.Nickname, 64),
		AvatarURL:     "",
		IsEduVerified: false,
		Role:          model.UserRoleStudent,
		Status:        model.UserStatusActive,
		AIQuotaTier:   model.AIQuotaTierBasic,
		TokenVersion:  1,
		LastLoginAt:   &now,
		LastLoginIP:   loginIP,
		CreatedAt:     now,
		UpdatedAt:     now,
	}

	if err := s.users.CreateUser(ctx, user); err != nil {
		if errors.Is(err, repository.ErrDuplicateEmail) {
			return AuthResultDTO{}, ErrEmailAlreadyExists
		}
		return AuthResultDTO{}, err
	}

	token, _, err := s.jwt.Sign(user, now)
	if err != nil {
		return AuthResultDTO{}, err
	}

	return AuthResultDTO{
		AccessToken: token,
		TokenType:   "Bearer",
		ExpiresIn:   int64(s.jwt.AccessTTL().Seconds()),
		User:        toUserProfileDTO(user, s.loc),
	}, nil
}

// Login verifies email/password, rejects blocked or soft-deleted users, updates
// last_login_at/last_login_ip, and issues a signed JWT.
func (s *AuthService) Login(ctx context.Context, input LoginInput) (AuthResultDTO, error) {
	email, err := normalizeAndValidateEmail(input.Email)
	if err != nil {
		return AuthResultDTO{}, ErrInvalidCredentials
	}
	if input.Password == "" || len(input.Password) > maxPasswordBytes {
		return AuthResultDTO{}, ErrInvalidCredentials
	}

	user, err := s.users.GetActiveUserByEmail(ctx, email)
	if errors.Is(err, repository.ErrNotFound) {
		_ = bcrypt.CompareHashAndPassword(dummyBcryptHash, []byte(input.Password))
		return AuthResultDTO{}, ErrInvalidCredentials
	}
	if err != nil {
		return AuthResultDTO{}, err
	}

	if err := bcrypt.CompareHashAndPassword([]byte(user.PasswordHash), []byte(input.Password)); err != nil {
		return AuthResultDTO{}, ErrInvalidCredentials
	}

	if user.Status != model.UserStatusActive {
		return AuthResultDTO{}, ErrAccountBlocked
	}

	now := time.Now().In(s.loc)
	loginIP := truncateIP(input.ClientIP)
	if err := s.users.UpdateLastLogin(ctx, user.PublicID, now, loginIP); err != nil {
		return AuthResultDTO{}, err
	}
	user.LastLoginAt = &now
	user.LastLoginIP = loginIP

	token, _, err := s.jwt.Sign(user, now)
	if err != nil {
		return AuthResultDTO{}, err
	}

	return AuthResultDTO{
		AccessToken: token,
		TokenType:   "Bearer",
		ExpiresIn:   int64(s.jwt.AccessTTL().Seconds()),
		User:        toUserProfileDTO(user, s.loc),
	}, nil
}

func normalizeAndValidateEmail(raw string) (string, error) {
	email := strings.ToLower(strings.TrimSpace(raw))
	if email == "" || len(email) > maxEmailLen {
		return "", ErrInvalidEmail
	}
	for _, r := range email {
		if unicode.IsSpace(r) || unicode.IsControl(r) {
			return "", ErrInvalidEmail
		}
	}
	addr, err := mail.ParseAddress(email)
	if err != nil || addr.Address != email {
		return "", ErrInvalidEmail
	}
	at := strings.LastIndexByte(email, '@')
	if at <= 0 || at >= len(email)-1 {
		return "", ErrInvalidEmail
	}
	domain := email[at+1:]
	if !strings.Contains(domain, ".") || strings.HasPrefix(domain, ".") || strings.HasSuffix(domain, ".") {
		return "", ErrInvalidEmail
	}
	return email, nil
}

func truncateIP(ip string) string {
	trimmed := strings.TrimSpace(ip)
	if len(trimmed) > maxIPLen {
		return trimmed[:maxIPLen]
	}
	return trimmed
}

func toUserProfileDTO(u *model.User, loc *time.Location) UserProfileDTO {
	var lastLogin string
	if u.LastLoginAt != nil && !u.LastLoginAt.IsZero() {
		lastLogin = u.LastLoginAt.In(loc).Format(time.RFC3339)
	}
	var created string
	if !u.CreatedAt.IsZero() {
		created = u.CreatedAt.In(loc).Format(time.RFC3339)
	}
	return UserProfileDTO{
		PublicID:      u.PublicID,
		Email:         u.Email,
		Nickname:      u.Nickname,
		AvatarURL:     u.AvatarURL,
		IsEduVerified: u.IsEduVerified,
		Role:          u.Role,
		Status:        u.Status,
		AIQuotaTier:   u.AIQuotaTier,
		LastLoginAt:   lastLogin,
		CreatedAt:     created,
	}
}
