package service

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

const quotaKeyPrefix = "jiaoliu:quota:ai:"

var ErrQuotaExceeded = errors.New("daily AI quota exceeded")

// QuotaStore abstracts atomic daily quota tracking in Redis.
type QuotaStore interface {
	ConsumeQuota(ctx context.Context, key string, limit int, ttl time.Duration) (used int, allowed bool, err error)
	RefundQuota(ctx context.Context, key string) error
	GetQuotaUsed(ctx context.Context, key string) (int, error)
}

// QuotaStatus reports a user's daily AI usage and reset window in Asia/Shanghai.
// Key records the exact Redis key consumed so Refund targets the same day even
// if an upstream failure occurs after Shanghai midnight.
type QuotaStatus struct {
	Key       string `json:"-"`
	Date      string `json:"date"`
	Tier      uint8  `json:"tier"`
	Limit     int    `json:"limit"`
	Used      int    `json:"used"`
	Remaining int    `json:"remaining"`
	ResetAt   string `json:"resetAt"`
}

// QuotaService enforces per-user daily AI quotas keyed by public_id and
// YYYY-MM-DD in Asia/Shanghai (per docs/jiaoliu_agent.md).
type QuotaService struct {
	store      QuotaStore
	loc        *time.Location
	tier1Daily int
	tier2Daily int
	nowFn      func() time.Time
}

func NewQuotaService(store QuotaStore, loc *time.Location, tier1Daily, tier2Daily int) *QuotaService {
	if loc == nil {
		loc = time.UTC
	}
	if tier1Daily < 1 {
		tier1Daily = 3
	}
	if tier2Daily < 1 {
		tier2Daily = 10
	}
	return &QuotaService{
		store:      store,
		loc:        loc,
		tier1Daily: tier1Daily,
		tier2Daily: tier2Daily,
		nowFn:      time.Now,
	}
}

// DailyLimit returns the configured daily AI call allowance for an ai_quota_tier.
func (s *QuotaService) DailyLimit(tier uint8) int {
	if tier >= model.AIQuotaTierEduVerified {
		return s.tier2Daily
	}
	return s.tier1Daily
}

// Consume atomically consumes 1 AI quota unit for publicID on the current
// Asia/Shanghai calendar date, returning ErrQuotaExceeded when exhausted.
func (s *QuotaService) Consume(ctx context.Context, publicID string, tier uint8) (QuotaStatus, error) {
	now := s.nowFn().In(s.loc)
	limit := s.DailyLimit(tier)
	dateStr, nextMidnight, ttl := s.dayWindow(now)
	key := quotaKey(dateStr, publicID)

	used, allowed, err := s.store.ConsumeQuota(ctx, key, limit, ttl)
	if err != nil {
		return QuotaStatus{}, err
	}

	remaining := limit - used
	if remaining < 0 {
		remaining = 0
	}
	status := QuotaStatus{
		Key:       key,
		Date:      dateStr,
		Tier:      tier,
		Limit:     limit,
		Used:      used,
		Remaining: remaining,
		ResetAt:   nextMidnight.Format(time.RFC3339),
	}
	if !allowed {
		return status, ErrQuotaExceeded
	}
	return status, nil
}

// Refund returns 1 consumed quota unit using the exact key recorded by Consume,
// ensuring refunds across Asia/Shanghai midnight still credit the consumed day.
func (s *QuotaService) Refund(ctx context.Context, consumed QuotaStatus) error {
	if consumed.Key == "" {
		return ErrInvalidParameter
	}
	return s.store.RefundQuota(ctx, consumed.Key)
}

// Status returns the caller's current daily AI quota usage without consuming a unit.
func (s *QuotaService) Status(ctx context.Context, publicID string, tier uint8) (QuotaStatus, error) {
	now := s.nowFn().In(s.loc)
	limit := s.DailyLimit(tier)
	dateStr, nextMidnight, _ := s.dayWindow(now)
	used, err := s.store.GetQuotaUsed(ctx, quotaKey(dateStr, publicID))
	if err != nil {
		return QuotaStatus{}, err
	}
	remaining := limit - used
	if remaining < 0 {
		remaining = 0
	}
	return QuotaStatus{
		Key:       quotaKey(dateStr, publicID),
		Date:      dateStr,
		Tier:      tier,
		Limit:     limit,
		Used:      used,
		Remaining: remaining,
		ResetAt:   nextMidnight.Format(time.RFC3339),
	}, nil
}

func (s *QuotaService) dayWindow(now time.Time) (string, time.Time, time.Duration) {
	local := now.In(s.loc)
	dateStr := local.Format("2006-01-02")
	nextMidnight := time.Date(local.Year(), local.Month(), local.Day()+1, 0, 0, 0, 0, s.loc)
	ttl := nextMidnight.Sub(local)
	if ttl < time.Second {
		ttl = time.Second
	}
	return dateStr, nextMidnight, ttl
}

func quotaKey(dateStr, publicID string) string {
	return fmt.Sprintf("%s%s:%s", quotaKeyPrefix, dateStr, publicID)
}
