package repository

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/redis/go-redis/v9"
	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
)

const (
	redisDialTimeout  = 5 * time.Second
	redisReadTimeout  = 3 * time.Second
	redisWriteTimeout = 3 * time.Second
	redisPoolSize     = 20

	authBlacklistKeyPrefix = "jiaoliu:auth:blacklist:"
	authUserStateKeyPrefix = "jiaoliu:auth:user:"
)

// CachedUserAuthState stores minimal auth enforcement state in Redis keyed by public_id.
// Status == 0 represents a soft-deleted tombstone so stale cache fills can never revive
// a deleted account's prior token_version.
type CachedUserAuthState struct {
	EmailVerified bool   `json:"email_verified"`
	Status        uint8  `json:"status"`
	TokenVersion  uint32 `json:"token_version"`
	Role          uint8  `json:"role"`
}

// monotonicUserStateScript atomically writes user auth state only when no newer
// token_version is already cached, preventing a concurrent cache-miss fill from
// overwriting a password-change, ban, or deletion revocation.
var monotonicUserStateScript = redis.NewScript(`
local key = KEYS[1]
local incomingVer = tonumber(ARGV[1])
local payload = ARGV[2]
local ttlMs = tonumber(ARGV[3])

local cur = redis.call("GET", key)
if cur then
  local ok, decoded = pcall(cjson.decode, cur)
  if ok and decoded and decoded.token_version then
    if tonumber(decoded.token_version) > incomingVer or
       (tonumber(decoded.token_version) == incomingVer and decoded.email_verified and not cjson.decode(payload).email_verified) then
      return 0
    end
  end
end

redis.call("SET", key, payload, "PX", ttlMs)
return 1
`)

func redisTLS(enabled bool) *tls.Config {
	if enabled {
		return &tls.Config{MinVersion: tls.VersionTLS12}
	}
	return nil
}

// Admin writes only this short-lived marker. While present, MySQL wins over
// cached state, including any concurrent fill that started before a ban.
func RevocationKey(id string) string { return "jiaoliu:auth:invalidate:" + id }

// ResultCache returns the existing client when no separate instance is configured.
// The optional instance connects lazily. Its outage must not block authentication
// or redirect private result writes into the security state store.
func ResultCache(primary *redis.Client, cfg config.RedisConfig) *redis.Client {
	if cfg.Addr == "" {
		return primary
	}
	return redis.NewClient(&redis.Options{TLSConfig: redisTLS(cfg.TLS),
		Addr: cfg.Addr, Password: cfg.Password, DB: cfg.DB, PoolSize: redisPoolSize,
		DialTimeout: time.Second, ReadTimeout: time.Second, WriteTimeout: time.Second,
		MaxRetries: -1, DialerRetries: 1,
	})
}

// OpenRedis initializes a go-redis/v9 client and verifies connectivity with Ping.
func OpenRedis(ctx context.Context, cfg config.RedisConfig, log *zap.Logger) (*redis.Client, error) {
	client := redis.NewClient(&redis.Options{TLSConfig: redisTLS(cfg.TLS),
		Addr:         cfg.Addr,
		Password:     cfg.Password,
		DB:           cfg.DB,
		DialTimeout:  redisDialTimeout,
		ReadTimeout:  redisReadTimeout,
		WriteTimeout: redisWriteTimeout,
		PoolSize:     redisPoolSize,
	})

	pingCtx, cancel := context.WithTimeout(ctx, redisDialTimeout)
	defer cancel()
	if err := client.Ping(pingCtx).Err(); err != nil {
		_ = client.Close()
		return nil, fmt.Errorf("ping redis: %w", err)
	}

	if log != nil {
		log.Info("connected to redis",
			zap.String("addr", cfg.Addr),
			zap.Int("db", cfg.DB),
		)
	}
	return client, nil
}

// PingRedis returns a readiness CheckFunc verifying Redis connectivity.
func PingRedis(client *redis.Client) func(ctx context.Context) error {
	return func(ctx context.Context) error {
		if client == nil {
			return errors.New("redis client is nil")
		}
		return client.Ping(ctx).Err()
	}
}

// CloseRedis closes the Redis connection pool cleanly.
func CloseRedis(client *redis.Client) error {
	if client == nil {
		return nil
	}
	return client.Close()
}

// RedisAuthStateStore manages JWT jti blacklists and user auth state cache in Redis.
type RedisAuthStateStore struct {
	client *redis.Client
}

func NewRedisAuthStateStore(client *redis.Client) *RedisAuthStateStore {
	return &RedisAuthStateStore{client: client}
}

func (s *RedisAuthStateStore) BlacklistToken(ctx context.Context, jti string, ttl time.Duration) error {
	if ttl <= 0 {
		return nil
	}
	if err := s.client.Set(ctx, authBlacklistKeyPrefix+jti, "1", ttl).Err(); err != nil {
		return fmt.Errorf("blacklist token jti: %w", err)
	}
	return nil
}

func (s *RedisAuthStateStore) IsTokenBlacklisted(ctx context.Context, jti string) (bool, error) {
	n, err := s.client.Exists(ctx, authBlacklistKeyPrefix+jti).Result()
	if err != nil {
		return false, fmt.Errorf("check token blacklist: %w", err)
	}
	return n > 0, nil
}

func (s *RedisAuthStateStore) GetUserAuthState(ctx context.Context, publicID string) (CachedUserAuthState, bool, error) {
	values, err := s.client.MGet(ctx, authUserStateKeyPrefix+publicID, RevocationKey(publicID)).Result()
	if err != nil {
		return CachedUserAuthState{}, false, err
	}
	raw, ok := values[0].(string)
	if !ok || values[1] != nil || !strings.Contains(raw, `"email_verified":`) {
		return CachedUserAuthState{}, false, nil
	}
	var state CachedUserAuthState
	if err := json.Unmarshal([]byte(raw), &state); err != nil {
		return CachedUserAuthState{}, false, nil
	}
	return state, true, nil
}

func (s *RedisAuthStateStore) SetUserAuthState(ctx context.Context, publicID string, state CachedUserAuthState, ttl time.Duration) error {
	if ttl <= 0 {
		return nil
	}
	if ttl > 5*time.Minute {
		ttl = 5 * time.Minute
	}
	raw, err := json.Marshal(state)
	if err != nil {
		return fmt.Errorf("marshal user auth state: %w", err)
	}
	if err := monotonicUserStateScript.Run(
		ctx,
		s.client,
		[]string{authUserStateKeyPrefix + publicID},
		state.TokenVersion,
		string(raw),
		ttl.Milliseconds(),
	).Err(); err != nil {
		return fmt.Errorf("set monotonic user auth state: %w", err)
	}
	return nil
}

func (s *RedisAuthStateStore) DeleteUserAuthState(ctx context.Context, publicID string) error {
	if err := s.client.Del(ctx, authUserStateKeyPrefix+publicID).Err(); err != nil {
		return fmt.Errorf("delete user auth state: %w", err)
	}
	return nil
}
