package service

import (
	"context"
	"errors"
	"fmt"
	"net/mail"
	"strings"
	"time"
	"unicode"

	"go.uber.org/zap"
	"golang.org/x/crypto/bcrypt"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/mailer"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
)

const (
	maxPasswordBytes = 30 * 4 // UTF-8 input bound

	maxEmailLen           = 128
	maxIPLen              = 45
	userAuthStateCacheTTL = 5 * time.Minute
)

var (
	ErrEmailAlreadyExists  = errors.New("email is already registered")
	ErrPendingVerification = errors.New("email confirmation required")
	ErrInvalidCredentials  = errors.New("invalid email or password")
	ErrAccountBlocked      = errors.New("account is frozen or blocked")
	ErrTokenRevoked        = errors.New("token has been revoked")
	ErrUserNotFound        = errors.New("user not found")
	ErrInvalidEmail        = errors.New("invalid email address")
	ErrWeakPassword        = errors.New("invalid password complexity or length")
)

// dummyBcryptHash is compared when an email does not exist to keep login timing uniform.
var dummyBcryptHash = []byte("$2a$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy")

// UserStore defines the persistence contract needed by AuthService.
type UserStore interface {
	StageRegistration(ctx context.Context, email, hash, nickname string) error
	ConfirmRegistration(ctx context.Context, token, publicID string) error
	GetActiveUserByEmail(ctx context.Context, email string) (*model.User, error)
	GetActiveUserByPublicID(ctx context.Context, publicID string) (*model.User, error)
	UpdateLastLogin(ctx context.Context, publicID string, loginAt time.Time, loginIP string) error
	UpdatePasswordAndBumpVersion(ctx context.Context, publicID, newPasswordHash string) (repository.CachedUserAuthState, error)
	SoftDeleteAndRewriteEmail(ctx context.Context, publicID string, now time.Time) (uint32, error)
}

// AuthStateStore abstracts Redis JWT jti blacklisting and user auth state caching.
type AuthStateStore interface {
	BlacklistToken(ctx context.Context, jti string, ttl time.Duration) error
	IsTokenBlacklisted(ctx context.Context, jti string) (bool, error)
	GetUserAuthState(ctx context.Context, publicID string) (repository.CachedUserAuthState, bool, error)
	SetUserAuthState(ctx context.Context, publicID string, state repository.CachedUserAuthState, ttl time.Duration) error
	DeleteUserAuthState(ctx context.Context, publicID string) error
}

// AuthenticatedUser represents a verified caller extracted from a valid JWT
// and cross-checked against Redis blacklist + current (status, token_version).
type AuthenticatedUser struct {
	EmailVerified bool
	PublicID      string
	JTI           string
	Role          uint8
	TokenVersion  uint32
	ExpiresAt     time.Time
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
	PublicID               string     `json:"publicId"`
	Email                  string     `json:"email"`
	Nickname               string     `json:"nickname"`
	AvatarURL              string     `json:"avatarUrl"`
	EmailVerifiedAt        *time.Time `json:"emailVerifiedAt"`
	CampusSchool           string     `json:"campusSchool,omitempty"`
	EmailChangeAvailableAt string     `json:"emailChangeAvailableAt,omitempty"`
	IsEduVerified          bool       `json:"isEduVerified"`
	Role                   uint8      `json:"role"`
	Status                 uint8      `json:"status"`
	AIQuotaTier            uint8      `json:"aiQuotaTier"`
	LastLoginAt            string     `json:"lastLoginAt,omitempty"`
	CreatedAt              string     `json:"createdAt"`
}

// AuthResultDTO is returned only on successful login.
type AuthResultDTO struct {
	AccessToken string         `json:"accessToken"`
	TokenType   string         `json:"tokenType"`
	ExpiresIn   int64          `json:"expiresIn"`
	User        UserProfileDTO `json:"user"`
}

// AuthService manages account lifecycle, JWT verification, Redis revocation, and audit logging.
type AuthService struct {
	users      UserStore
	state      AuthStateStore
	jwt        *JWTManager
	loc        *time.Location
	log        *zap.Logger
	bcryptCost int
}

func NewAuthService(users UserStore, state AuthStateStore, jwt *JWTManager, loc *time.Location, log *zap.Logger) *AuthService {
	if loc == nil {
		loc = time.UTC
	}
	if log == nil {
		log = zap.NewNop()
	}
	return &AuthService{
		users:      users,
		state:      state,
		jwt:        jwt,
		loc:        loc,
		log:        log,
		bcryptCost: bcrypt.DefaultCost,
	}
}

// Register queues a confirmation without creating an account or a session.
func (s *AuthService) Register(ctx context.Context, input RegisterInput) error {
	email, err := normalizeAndValidateEmail(input.Email)
	if err != nil {
		return err
	}
	if !validPassword(input.Password) {
		return ErrWeakPassword
	}
	hash, err := hashPassword(input.Password, s.bcryptCost)
	if err != nil {
		return err
	}
	err = s.users.StageRegistration(ctx, email, string(hash), model.CleanText(input.Nickname, 64))
	if errors.Is(err, repository.ErrDuplicateEmail) {
		return ErrEmailAlreadyExists
	}
	return err
}

func (s *AuthService) ConfirmRegistration(ctx context.Context, token string) error {
	if len(token) != 64 {
		return mailer.ErrInvalid
	}
	id, err := newUUIDv4()
	if err != nil {
		return err
	}
	return s.users.ConfirmRegistration(ctx, token, id)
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

	if err := comparePassword(user.PasswordHash, input.Password); err != nil {
		return AuthResultDTO{}, ErrInvalidCredentials
	}

	if user.Status != model.UserStatusActive {
		return AuthResultDTO{}, ErrAccountBlocked
	}

	// Legacy accounts may predate confirmation-before-creation.
	if user.EmailVerifiedAt == nil {
		err := s.RequestAction(ctx, user.PublicID, "", mailer.Verify)
		if err != nil && !errors.Is(err, mailer.ErrLimit) {
			return AuthResultDTO{}, err
		}
		return AuthResultDTO{}, ErrPendingVerification
	}
	now := time.Now().In(s.loc)
	loginIP := truncateIP(input.ClientIP)
	if err := s.users.UpdateLastLogin(ctx, user.PublicID, now, loginIP); err != nil {
		return AuthResultDTO{}, err
	}
	user.LastLoginAt = &now
	user.LastLoginIP = loginIP

	if s.state != nil {
		_ = s.state.SetUserAuthState(ctx, user.PublicID, repository.CachedUserAuthState{
			EmailVerified: user.EmailVerifiedAt != nil,
			Status:        user.Status,
			TokenVersion:  user.TokenVersion,
			Role:          user.Role,
		}, userAuthStateCacheTTL)
	}

	token, _, err := s.jwt.Sign(user, now)
	if err != nil {
		return AuthResultDTO{}, err
	}

	s.log.Info("audit",
		zap.String("action", "auth.login"),
		zap.String("actor_public_id", user.PublicID),
		zap.Uint8("role", user.Role),
	)

	return AuthResultDTO{
		AccessToken: token,
		TokenType:   "Bearer",
		ExpiresIn:   int64(s.jwt.AccessTTL().Seconds()),
		User:        toUserProfileDTO(user, s.loc),
	}, nil
}

// AuthenticateToken validates the JWT signature/expiry, Redis jti blacklist,
// and current account (status, token_version, role) with MySQL fallback on cache miss.
func (s *AuthService) AuthenticateToken(ctx context.Context, rawToken string) (AuthenticatedUser, error) {
	now := time.Now().In(s.loc)
	claims, err := s.jwt.Verify(rawToken, now)
	if err != nil {
		return AuthenticatedUser{}, ErrInvalidToken
	}

	if claims.Role == model.UserRoleAdmin {
		return AuthenticatedUser{}, ErrTokenRevoked
	}
	if s.state != nil {
		blacklisted, err := s.state.IsTokenBlacklisted(ctx, claims.JTI)
		if err != nil {
			return AuthenticatedUser{}, fmt.Errorf("check blacklist: %w", err)
		}
		if blacklisted {
			return AuthenticatedUser{}, ErrTokenRevoked
		}
	}

	var authState repository.CachedUserAuthState
	var cacheHit bool
	if s.state != nil {
		cached, hit, err := s.state.GetUserAuthState(ctx, claims.Sub)
		if err == nil && hit {
			authState = cached
			cacheHit = true
		}
	}

	if !cacheHit {
		user, err := s.users.GetActiveUserByPublicID(ctx, claims.Sub)
		if errors.Is(err, repository.ErrNotFound) {
			return AuthenticatedUser{}, ErrInvalidToken
		}
		if err != nil {
			return AuthenticatedUser{}, err
		}
		authState = repository.CachedUserAuthState{
			EmailVerified: user.EmailVerifiedAt != nil,
			Status:        user.Status,
			TokenVersion:  user.TokenVersion,
			Role:          user.Role,
		}
		if s.state != nil {
			_ = s.state.SetUserAuthState(ctx, claims.Sub, authState, userAuthStateCacheTTL)
		}
	}

	if authState.Status == 0 {
		return AuthenticatedUser{}, ErrInvalidToken
	}
	if authState.Status != model.UserStatusActive {
		return AuthenticatedUser{}, ErrAccountBlocked
	}
	if authState.TokenVersion != claims.TokenVersion {
		return AuthenticatedUser{}, ErrTokenRevoked
	}

	return AuthenticatedUser{
		PublicID:      claims.Sub,
		JTI:           claims.JTI,
		EmailVerified: authState.EmailVerified,
		Role:          authState.Role,
		TokenVersion:  authState.TokenVersion,
		ExpiresAt:     time.Unix(claims.ExpiresAt, 0).In(s.loc),
	}, nil
}

// Logout blacklists the caller's token jti in Redis for its remaining lifetime.
func (s *AuthService) Logout(ctx context.Context, caller AuthenticatedUser) error {
	if s.state != nil {
		remaining := time.Until(caller.ExpiresAt)
		if remaining > 0 {
			if err := s.state.BlacklistToken(ctx, caller.JTI, remaining); err != nil {
				return err
			}
		}
	}
	s.log.Info("audit",
		zap.String("action", "auth.logout"),
		zap.String("actor_public_id", caller.PublicID),
	)
	return nil
}

// GetProfile returns the public profile for an active user by public_id.
func (s *AuthService) GetProfile(ctx context.Context, publicID string) (UserProfileDTO, error) {
	user, err := s.users.GetActiveUserByPublicID(ctx, publicID)
	if errors.Is(err, repository.ErrNotFound) {
		return UserProfileDTO{}, ErrUserNotFound
	}
	if err != nil {
		return UserProfileDTO{}, err
	}
	return toUserProfileDTO(user, s.loc), nil
}

// ChangePassword verifies currentPassword, updates password_hash, atomically
// increments token_version, and invalidates Redis user state so all prior JWTs
// fail immediately.
func (s *AuthService) ChangePassword(ctx context.Context, publicID, currentPassword, newPassword string) error {
	if !validPassword(newPassword) {
		return ErrWeakPassword
	}
	if currentPassword == "" || len(currentPassword) > maxPasswordBytes {
		return ErrInvalidCredentials
	}

	user, err := s.users.GetActiveUserByPublicID(ctx, publicID)
	if errors.Is(err, repository.ErrNotFound) {
		return ErrUserNotFound
	}
	if err != nil {
		return err
	}

	if err := comparePassword(user.PasswordHash, currentPassword); err != nil {
		return ErrInvalidCredentials
	}

	newHash, err := hashPassword(newPassword, s.bcryptCost)
	if err != nil {
		return fmt.Errorf("hash new password: %w", err)
	}

	newState, err := s.users.UpdatePasswordAndBumpVersion(ctx, publicID, string(newHash))
	if errors.Is(err, repository.ErrNotFound) {
		return ErrUserNotFound
	}
	if err != nil {
		return err
	}

	// Write-through the incremented token_version atomically (monotonic Lua script)
	// so any concurrent cache-miss fill carrying an older token_version is rejected.
	if s.state != nil {
		if err := s.state.SetUserAuthState(ctx, publicID, newState, userAuthStateCacheTTL); err != nil {
			return err
		}
	}

	s.log.Info("audit",
		zap.String("action", "auth.change_password"),
		zap.String("actor_public_id", publicID),
		zap.Uint32("token_version", newState.TokenVersion),
	)
	return nil
}

// DeleteAccount transactionally soft-deletes the user, rewrites email within
// VARCHAR(128) for re-registration, bumps token_version, and writes a monotonic
// tombstone into Redis so concurrent cache fills cannot revive old tokens.
func (s *AuthService) DeleteAccount(ctx context.Context, caller AuthenticatedUser) error {
	now := time.Now().In(s.loc)
	newVersion, err := s.users.SoftDeleteAndRewriteEmail(ctx, caller.PublicID, now)
	if err != nil {
		if errors.Is(err, repository.ErrNotFound) {
			return ErrUserNotFound
		}
		return err
	}
	if s.state != nil {
		tombstone := repository.CachedUserAuthState{
			Status:       0, // deleted tombstone
			TokenVersion: newVersion,
			Role:         0,
		}
		_ = s.state.SetUserAuthState(ctx, caller.PublicID, tombstone, userAuthStateCacheTTL)
		if remaining := time.Until(caller.ExpiresAt); remaining > 0 {
			_ = s.state.BlacklistToken(ctx, caller.JTI, remaining)
		}
	}

	s.log.Info("audit",
		zap.String("action", "auth.delete_account"),
		zap.String("actor_public_id", caller.PublicID),
	)
	return nil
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
	var emailChangeAvailable string
	if u.EmailChangeAvailableAt != nil && !u.EmailChangeAvailableAt.IsZero() && u.EmailChangeAvailableAt.After(time.Now()) {
		emailChangeAvailable = u.EmailChangeAvailableAt.In(loc).Format(time.RFC3339)
	}
	return UserProfileDTO{
		PublicID:               u.PublicID,
		Email:                  u.Email,
		Nickname:               u.Nickname,
		AvatarURL:              u.AvatarURL,
		EmailVerifiedAt:        u.EmailVerifiedAt,
		CampusSchool:           u.CampusSchool,
		EmailChangeAvailableAt: emailChangeAvailable,
		IsEduVerified:          u.EmailVerifiedAt != nil && u.IsEduVerified,
		Role:                   u.Role,
		Status:                 u.Status,
		AIQuotaTier:            u.AIQuotaTier,
		LastLoginAt:            lastLogin,
		CreatedAt:              created,
	}
}

type actionStore interface {
	RequestAction(context.Context, string, string, string) error
	Confirm(context.Context, string, string, string) (string, repository.CachedUserAuthState, error)
}

func (s *AuthService) RequestAction(ctx context.Context, id, email, purpose string) error {
	store, ok := s.users.(actionStore)
	if !ok {
		return ErrInvalidParameter
	}
	if purpose == mailer.Reset {
		var err error
		if email, err = normalizeAndValidateEmail(email); err != nil {
			return err
		}
	}
	return store.RequestAction(ctx, id, email, purpose)
}
func sessionBinding(u AuthenticatedUser) string { return "session:" + u.PublicID + ":" + u.JTI + ":" }

func (s *AuthService) RequestSessionReset(ctx context.Context, u AuthenticatedUser) error {
	store, ok := s.users.(interface {
		RequestSessionReset(context.Context, string, uint32, string) error
	})
	if !ok || u.JTI == "" {
		return ErrInvalidToken
	}
	return store.RequestSessionReset(ctx, u.PublicID, u.TokenVersion, sessionBinding(u))
}

func (s *AuthService) ConfirmAction(ctx context.Context, token, password, purpose string, caller AuthenticatedUser) error {
	store, ok := s.users.(actionStore)
	if !ok || len(token) != 64 {
		return mailer.ErrInvalid
	}
	if purpose == mailer.ChangeEmail || purpose == mailer.SessionReset {
		if caller.JTI == "" || caller.PublicID == "" {
			return ErrInvalidToken
		}
		token = sessionBinding(caller) + token
		if purpose == mailer.SessionReset {
			purpose = mailer.Reset
		}
	}
	var hash []byte
	if purpose == mailer.Reset {
		if !validPassword(password) {
			return ErrWeakPassword
		}
		var err error
		hash, err = hashPassword(password, s.bcryptCost)
		if err != nil {
			return err
		}
	}
	id, state, err := store.Confirm(ctx, token, purpose, string(hash))
	if err != nil {
		return err
	}
	if s.state != nil {
		if err := s.state.SetUserAuthState(context.WithoutCancel(ctx), id, state, userAuthStateCacheTTL); err != nil {
			_ = s.state.DeleteUserAuthState(context.WithoutCancel(ctx), id)
			s.log.Error("account action committed; auth cache unavailable")
		}
	}
	return nil
}

type profileStore interface {
	SetNickname(context.Context, string, uint32, string) error
	ChangeEmail(context.Context, string, uint32, string, string) error
}

func (s *AuthService) SetNickname(ctx context.Context, caller AuthenticatedUser, nickname string) error {
	store, ok := s.users.(profileStore)
	if !ok {
		return ErrInvalidParameter
	}
	return store.SetNickname(ctx, caller.PublicID, caller.TokenVersion, model.CleanText(nickname, 64))
}

func (s *AuthService) ChangeEmail(ctx context.Context, caller AuthenticatedUser, raw, password string) error {
	store, ok := s.users.(profileStore)
	if !ok {
		return ErrInvalidParameter
	}
	email, err := normalizeAndValidateEmail(raw)
	if err != nil {
		return err
	}
	u, err := s.users.GetActiveUserByPublicID(ctx, caller.PublicID)
	if err != nil {
		return err
	}
	if u.TokenVersion != caller.TokenVersion {
		return ErrTokenRevoked
	}
	if len(password) > maxPasswordBytes || comparePassword(u.PasswordHash, password) != nil {
		return ErrInvalidCredentials
	}
	if strings.EqualFold(email, u.Email) {
		return ErrInvalidParameter
	}
	if caller.JTI == "" {
		return ErrInvalidToken
	}
	err = store.ChangeEmail(ctx, caller.PublicID, caller.TokenVersion, email, sessionBinding(caller))
	if errors.Is(err, repository.ErrDuplicateEmail) {
		return ErrEmailAlreadyExists
	}
	return err
}
