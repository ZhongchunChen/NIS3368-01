package repository

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"
)

const (
	rateLimitKeyPrefix  = "jiaoliu:ratelimit:"
	queryCacheKeyPrefix = "jiaoliu:cache:"
)

// Use Redis time for all instances. Only allowed requests consume space,
// so the sorted set is bounded even when callers repeatedly hit the limit.
var rateLimitScript = redis.NewScript(`
local key = KEYS[1]
local window, limit = tonumber(ARGV[1]), tonumber(ARGV[2])
local clock = redis.call("TIME")
local now = clock[1]*1000 + math.floor(clock[2]/1000)
redis.call("ZREMRANGEBYSCORE", key, "-inf", now-window)
local count = redis.call("ZCARD",key)
if count >= limit then
  local first = redis.call("ZRANGE",key,0,0,"WITHSCORES")
  return {limit+1, tonumber(first[2])+window-now}
end
redis.call("ZADD",key,now,ARGV[3])
redis.call("PEXPIRE",key,window)
return {count+1,0}
`)

// quotaConsumeScript atomically checks daily AI quota and increments only when
// current < limit, returning {new_or_current_count, allowed (1 or 0)}.
var quotaConsumeScript = redis.NewScript(`
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local ttlSec = tonumber(ARGV[2])
local cur = tonumber(redis.call("GET", key) or "0")
if cur >= limit then
  return {cur, 0}
end
local updated = redis.call("INCR", key)
if updated == 1 then
  redis.call("EXPIRE", key, ttlSec)
end
return {updated, 1}
`)

// quotaRefundScript atomically decrements a daily quota counter without going below 0.
var quotaRefundScript = redis.NewScript(`
local key = KEYS[1]
local cur = tonumber(redis.call("GET", key) or "0")
if cur <= 0 then
  return 0
end
return redis.call("DECR", key)
`)

// RedisRateLimiter implements sliding-window IP/scope rate limiting in Redis.
type RedisRateLimiter struct {
	client *redis.Client
}

func NewRedisRateLimiter(client *redis.Client) *RedisRateLimiter {
	return &RedisRateLimiter{client: client}
}

func (r *RedisRateLimiter) Allow(ctx context.Context, key string, limit int, window time.Duration) (bool, int, time.Duration, error) {
	if limit <= 0 || window <= 0 {
		return true, limit, 0, nil
	}
	var nonce [16]byte
	rand.Read(nonce[:])
	bucket := fmt.Sprintf("%ssliding:%x", rateLimitKeyPrefix, sha256.Sum256([]byte(key)))
	res, err := rateLimitScript.Run(ctx, r.client, []string{bucket}, max(1, window.Milliseconds()), limit, nonce[:]).Int64Slice()
	if err != nil {
		return false, 0, 0, fmt.Errorf("run rate limit script: %w", err)
	}
	if len(res) != 2 {
		return false, 0, 0, errors.New("unexpected rate limit script reply")
	}
	count := int(res[0])
	pttl := time.Duration(res[1]) * time.Millisecond
	if count > limit {
		return false, 0, pttl, nil
	}
	return true, limit - count, pttl, nil
}

// RedisQuotaStore manages atomic daily AI quota counters in Redis.
type RedisQuotaStore struct {
	client *redis.Client
}

func NewRedisQuotaStore(client *redis.Client) *RedisQuotaStore {
	return &RedisQuotaStore{client: client}
}

func (q *RedisQuotaStore) ConsumeQuota(ctx context.Context, key string, limit int, ttl time.Duration) (int, bool, error) {
	ttlSec := int64(ttl.Seconds())
	if ttlSec < 1 {
		ttlSec = 1
	}
	res, err := quotaConsumeScript.Run(ctx, q.client, []string{key}, limit, ttlSec).Int64Slice()
	if err != nil {
		return 0, false, fmt.Errorf("consume quota: %w", err)
	}
	if len(res) != 2 {
		return 0, false, errors.New("unexpected quota consume reply")
	}
	return int(res[0]), res[1] == 1, nil
}

func (q *RedisQuotaStore) RefundQuota(ctx context.Context, key string) error {
	if err := quotaRefundScript.Run(ctx, q.client, []string{key}).Err(); err != nil {
		return fmt.Errorf("refund quota: %w", err)
	}
	return nil
}

func (q *RedisQuotaStore) GetQuotaUsed(ctx context.Context, key string) (int, error) {
	val, err := q.client.Get(ctx, key).Int()
	if errors.Is(err, redis.Nil) {
		return 0, nil
	}
	if err != nil {
		return 0, fmt.Errorf("get quota used: %w", err)
	}
	return val, nil
}

// QueryCache abstracts snapshot-scoped read caching for catalog endpoints.
type QueryCache interface {
	Get(ctx context.Context, key string) ([]byte, bool, error)
	Set(ctx context.Context, key string, value []byte, ttl time.Duration) error
}

// RedisQueryCache implements QueryCache on top of go-redis/v9.
type RedisQueryCache struct {
	client *redis.Client
}

func NewRedisQueryCache(client *redis.Client) *RedisQueryCache {
	return &RedisQueryCache{client: client}
}

func (c *RedisQueryCache) Get(ctx context.Context, key string) ([]byte, bool, error) {
	val, err := c.client.Get(ctx, key).Bytes()
	if errors.Is(err, redis.Nil) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, fmt.Errorf("query cache get: %w", err)
	}
	return val, true, nil
}

func (c *RedisQueryCache) Set(ctx context.Context, key string, value []byte, ttl time.Duration) error {
	if ttl <= 0 {
		return nil
	}
	if err := c.client.Set(ctx, key, value, ttl).Err(); err != nil {
		return fmt.Errorf("query cache set: %w", err)
	}
	return nil
}

// BuildSnapshotCacheKey produces a deterministic Redis key scoped strictly to
// namespace, snapshotDate, and the normalized filter parameters. Importing a
// newer snapshot_date automatically bypasses older cached entries.
func BuildSnapshotCacheKey(namespace, snapshotDate string, params any) string {
	raw, err := json.Marshal(params)
	if err != nil {
		raw = []byte("{}")
	}
	sum := sha256.Sum256(raw)
	return fmt.Sprintf("%s%s:%s:%s", queryCacheKeyPrefix, namespace, snapshotDate, hex.EncodeToString(sum[:16]))
}
