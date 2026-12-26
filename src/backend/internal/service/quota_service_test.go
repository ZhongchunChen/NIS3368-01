package service

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

type fakeQuotaStore struct {
	counts map[string]int
	ttls   map[string]time.Duration
}

func newFakeQuotaStore() *fakeQuotaStore {
	return &fakeQuotaStore{
		counts: make(map[string]int),
		ttls:   make(map[string]time.Duration),
	}
}

func (f *fakeQuotaStore) ConsumeQuota(ctx context.Context, key string, limit int, ttl time.Duration) (int, bool, error) {
	cur := f.counts[key]
	if cur >= limit {
		return cur, false, nil
	}
	f.counts[key] = cur + 1
	f.ttls[key] = ttl
	return cur + 1, true, nil
}

func (f *fakeQuotaStore) RefundQuota(ctx context.Context, key string) error {
	if f.counts[key] > 0 {
		f.counts[key]--
	}
	return nil
}

func (f *fakeQuotaStore) GetQuotaUsed(ctx context.Context, key string) (int, error) {
	return f.counts[key], nil
}

type memQueryCache struct {
	entries map[string][]byte
	gets    int
	sets    int
}

func (m *memQueryCache) Get(ctx context.Context, key string) ([]byte, bool, error) {
	m.gets++
	v, ok := m.entries[key]
	return v, ok, nil
}

func (m *memQueryCache) Set(ctx context.Context, key string, value []byte, ttl time.Duration) error {
	m.sets++
	m.entries[key] = append([]byte(nil), value...)
	return nil
}

func TestQuotaService_DailyLimitRefundAndShanghaiRollover(t *testing.T) {
	loc, _ := time.LoadLocation("Asia/Shanghai")
	store := newFakeQuotaStore()
	svc := NewQuotaService(store, loc, 2, 5)
	ctx := context.Background()

	// 2026-12-11 23:55:00 +08:00 (still 2026-12-11 in Asia/Shanghai)
	current := time.Date(2026, 12, 11, 23, 55, 0, 0, loc)
	svc.nowFn = func() time.Time { return current }

	pubID := "11111111-1111-4111-8111-111111111111"

	st1, err := svc.Consume(ctx, pubID, model.AIQuotaTierBasic)
	if err != nil || st1.Used != 1 || st1.Remaining != 1 || st1.Date != "2026-12-11" {
		t.Fatalf("consume 1 = (%+v, %v)", st1, err)
	}
	if !strings.HasSuffix(st1.ResetAt, "+08:00") {
		t.Errorf("expected +08:00 resetAt, got %q", st1.ResetAt)
	}

	// Second succeeds, third exceeds tier 1 limit (2)
	if _, err := svc.Consume(ctx, pubID, model.AIQuotaTierBasic); err != nil {
		t.Fatalf("consume 2 failed: %v", err)
	}
	if _, err := svc.Consume(ctx, pubID, model.AIQuotaTierBasic); !errors.Is(err, ErrQuotaExceeded) {
		t.Fatalf("consume 3 err = %v, want ErrQuotaExceeded", err)
	}

	// Refund on upstream failure restores 1 slot using the consumed receipt
	if err := svc.Refund(ctx, st1); err != nil {
		t.Fatalf("Refund: %v", err)
	}
	stAfterRefund, err := svc.Status(ctx, pubID, model.AIQuotaTierBasic)
	if err != nil || stAfterRefund.Used != 1 || stAfterRefund.Remaining != 1 {
		t.Fatalf("after refund status = (%+v, %v)", stAfterRefund, err)
	}

	// Crossing midnight in Asia/Shanghai (00:01 +08:00): refunding a pre-midnight
	// consumption must credit 2026-12-11 and NEVER touch 2026-12-12's counter.
	preMidnight, err := svc.Consume(ctx, pubID, model.AIQuotaTierBasic)
	if err != nil || preMidnight.Date != "2026-12-11" || preMidnight.Used != 2 {
		t.Fatalf("preMidnight consume = (%+v, %v)", preMidnight, err)
	}

	current = time.Date(2026, 12, 12, 0, 1, 0, 0, loc)
	stNextConsume, err := svc.Consume(ctx, pubID, model.AIQuotaTierEduVerified)
	if err != nil || stNextConsume.Date != "2026-12-12" || stNextConsume.Used != 1 || stNextConsume.Limit != 5 {
		t.Fatalf("next day consume = (%+v, %v)", stNextConsume, err)
	}

	if err := svc.Refund(ctx, preMidnight); err != nil {
		t.Fatalf("midnight-crossing refund failed: %v", err)
	}
	if store.counts[preMidnight.Key] != 1 {
		t.Errorf("2026-12-11 count after refund = %d, want 1", store.counts[preMidnight.Key])
	}
	stNextCheck, err := svc.Status(ctx, pubID, model.AIQuotaTierEduVerified)
	if err != nil || stNextCheck.Used != 1 {
		t.Errorf("2026-12-12 count must stay untouched at 1, got %+v (err=%v)", stNextCheck, err)
	}
}

func TestSnapshotAwareQueryCache_InvalidatesAutomaticallyOnNewSnapshot(t *testing.T) {
	snapDate1 := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	snapDate2 := time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC)

	snapStore := &fakeSnapshotStore{
		snapshots: []model.FacultySnapshot{
			{SnapshotDate: snapDate1, PublicationYearFrom: 2022, PublicationYearTo: 2026, Manifest: model.JSONRaw(`{}`)},
		},
	}
	schoolStore := &fakeSchoolStore{
		schools: []model.School{
			{SnapshotDate: snapDate1, SchoolKey: "stanford", NameEN: "Stanford University"},
		},
	}
	cache := &memQueryCache{entries: make(map[string][]byte)}

	snapSvc := NewSnapshotService(snapStore)
	schoolSvc := NewSchoolService(snapSvc, schoolStore).WithCache(cache, time.Minute)
	ctx := context.Background()

	// First call populates cache for 2026-12-07
	f1, err := schoolSvc.GetFilters(ctx, "")
	if err != nil || f1.SnapshotDate != "2026-12-07" || cache.sets != 1 {
		t.Fatalf("first call = (%+v, %v) sets=%d", f1, err, cache.sets)
	}

	// Mutate underlying school store without changing snapshot: second call hits cache
	schoolStore.schools = append(schoolStore.schools, model.School{SnapshotDate: snapDate2, SchoolKey: "mit", NameEN: "MIT"})
	f2, err := schoolSvc.GetFilters(ctx, "")
	if err != nil || len(f2.Schools) != 1 || cache.sets != 1 {
		t.Fatalf("expected cache hit for 2026-12-07, got schools=%v sets=%d", f2.Schools, cache.sets)
	}

	// Insert newer snapshot 2026-12-14 -> cache key changes automatically and fresh data is served!
	snapStore.snapshots = append([]model.FacultySnapshot{
		{SnapshotDate: snapDate2, PublicationYearFrom: 2022, PublicationYearTo: 2026, Manifest: model.JSONRaw(`{}`)},
	}, snapStore.snapshots...)

	f3, err := schoolSvc.GetFilters(ctx, "")
	if err != nil || f3.SnapshotDate != "2026-12-14" || len(f3.Schools) != 2 || cache.sets != 2 {
		t.Fatalf("expected automatic cache bypass on newer snapshot, got %+v sets=%d", f3, cache.sets)
	}
}
