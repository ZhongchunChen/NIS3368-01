package service

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

var (
	ErrInvalidToken = errors.New("invalid or expired token")
)

type jwtHeader struct {
	Alg string `json:"alg"`
	Typ string `json:"typ"`
}

// TokenClaims represents the signed HS256 JWT payload issued by Jiaoliu.
type TokenClaims struct {
	Sub          string `json:"sub"`
	JTI          string `json:"jti"`
	Issuer       string `json:"iss"`
	IssuedAt     int64  `json:"iat"`
	ExpiresAt    int64  `json:"exp"`
	TokenVersion uint32 `json:"tv"`
	Role         uint8  `json:"role"`
}

// JWTManager signs and verifies RFC 7519 HS256 JWT tokens.
type JWTManager struct {
	secret    []byte
	issuer    string
	accessTTL time.Duration
}

func NewJWTManager(secret, issuer string, accessTTL time.Duration) (*JWTManager, error) {
	if strings.TrimSpace(secret) == "" {
		return nil, errors.New("jwt secret must not be empty")
	}
	if accessTTL <= 0 {
		return nil, errors.New("jwt access TTL must be positive")
	}
	return &JWTManager{
		secret:    []byte(secret),
		issuer:    issuer,
		accessTTL: accessTTL,
	}, nil
}

// AccessTTL returns the configured access token lifetime.
func (m *JWTManager) AccessTTL() time.Duration {
	return m.accessTTL
}

// Sign issues a signed HS256 JWT carrying sub=public_id, jti, tv=token_version, and role.
func (m *JWTManager) Sign(user *model.User, now time.Time) (string, TokenClaims, error) {
	jti, err := newUUIDv4()
	if err != nil {
		return "", TokenClaims{}, fmt.Errorf("generate jti: %w", err)
	}

	claims := TokenClaims{
		Sub:          user.PublicID,
		JTI:          jti,
		Issuer:       m.issuer,
		IssuedAt:     now.Unix(),
		ExpiresAt:    now.Add(m.accessTTL).Unix(),
		TokenVersion: user.TokenVersion,
		Role:         user.Role,
	}

	hdrBytes, err := json.Marshal(jwtHeader{Alg: "HS256", Typ: "JWT"})
	if err != nil {
		return "", TokenClaims{}, fmt.Errorf("marshal jwt header: %w", err)
	}
	payloadBytes, err := json.Marshal(claims)
	if err != nil {
		return "", TokenClaims{}, fmt.Errorf("marshal jwt claims: %w", err)
	}

	enc := base64.RawURLEncoding
	signingInput := enc.EncodeToString(hdrBytes) + "." + enc.EncodeToString(payloadBytes)
	sig := m.computeHMAC(signingInput)
	return signingInput + "." + enc.EncodeToString(sig), claims, nil
}

// Verify validates signature, strict HS256 algorithm pinning, issuer, and expiration.
func (m *JWTManager) Verify(token string, now time.Time) (TokenClaims, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return TokenClaims{}, ErrInvalidToken
	}

	enc := base64.RawURLEncoding
	hdrBytes, err := enc.DecodeString(parts[0])
	if err != nil {
		return TokenClaims{}, ErrInvalidToken
	}
	var hdr jwtHeader
	if err := json.Unmarshal(hdrBytes, &hdr); err != nil {
		return TokenClaims{}, ErrInvalidToken
	}
	if hdr.Alg != "HS256" || hdr.Typ != "JWT" {
		return TokenClaims{}, ErrInvalidToken
	}

	providedSig, err := enc.DecodeString(parts[2])
	if err != nil {
		return TokenClaims{}, ErrInvalidToken
	}
	expectedSig := m.computeHMAC(parts[0] + "." + parts[1])
	if !hmac.Equal(providedSig, expectedSig) {
		return TokenClaims{}, ErrInvalidToken
	}

	payloadBytes, err := enc.DecodeString(parts[1])
	if err != nil {
		return TokenClaims{}, ErrInvalidToken
	}
	var claims TokenClaims
	if err := json.Unmarshal(payloadBytes, &claims); err != nil {
		return TokenClaims{}, ErrInvalidToken
	}

	if claims.Sub == "" || claims.JTI == "" || claims.TokenVersion == 0 {
		return TokenClaims{}, ErrInvalidToken
	}
	if m.issuer != "" && claims.Issuer != m.issuer {
		return TokenClaims{}, ErrInvalidToken
	}
	if now.Unix() >= claims.ExpiresAt {
		return TokenClaims{}, ErrInvalidToken
	}
	return claims, nil
}

func (m *JWTManager) computeHMAC(signingInput string) []byte {
	mac := hmac.New(sha256.New, m.secret)
	_, _ = mac.Write([]byte(signingInput))
	return mac.Sum(nil)
}

func newUUIDv4() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	return fmt.Sprintf("%08x-%04x-%04x-%04x-%012x",
		b[0:4], b[4:6], b[6:8], b[8:10], b[10:16]), nil
}
