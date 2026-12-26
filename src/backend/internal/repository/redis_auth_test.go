package repository

import (
	"os"
	"testing"
	"time"

	"github.com/redis/go-redis/v9"
)

func TestEmailVerificationSurvivesLateCacheFill(t *testing.T) {
	socket := os.Getenv("JL_TEST_REDIS_SOCKET")
	if socket == "" {
		t.Skip("requires disposable Redis socket")
	}
	client := redis.NewClient(&redis.Options{Network: "unix", Addr: socket})
	defer client.Close()
	store := NewRedisAuthStateStore(client)
	ctx := t.Context()
	const id = "test-email-verified"
	defer store.DeleteUserAuthState(ctx, id)
	for _, verified := range []bool{false, true, false} {
		if err := store.SetUserAuthState(ctx, id, CachedUserAuthState{Status: 1, TokenVersion: 1, EmailVerified: verified}, time.Minute); err != nil {
			t.Fatal(err)
		}
	}
	if state, hit, err := store.GetUserAuthState(ctx, id); err != nil || !hit || !state.EmailVerified {
		t.Fatal("lost verification", state, err)
	}
}
