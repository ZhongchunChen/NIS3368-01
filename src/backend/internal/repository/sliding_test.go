package repository

import (
	"context"
	"github.com/redis/go-redis/v9"
	"os"
	"testing"
	"time"
)

func TestSlidingWindow(t *testing.T) {
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable Redis socket")
	}
	client := redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer client.Close()
	limiter := NewRedisRateLimiter(client)
	check := func(want bool, remaining int) {
		t.Helper()
		ok, n, wait, err := limiter.Allow(context.Background(), "test:window", 2, 400*time.Millisecond)
		if err != nil || ok != want || n != remaining || (!ok && wait <= 0) {
			t.Fatalf("allowed=%v left=%d wait=%v err=%v", ok, n, wait, err)
		}
	}
	check(true, 1)
	time.Sleep(250 * time.Millisecond)
	check(true, 0)
	check(false, 0)
	time.Sleep(200 * time.Millisecond)
	check(true, 0)
	check(false, 0)
}
