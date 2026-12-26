package repository

import (
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/redis/go-redis/v9"
	"testing"
)

func TestResultCacheIsolation(t *testing.T) {
	primary := redis.NewClient(&redis.Options{Addr: "primary:6379", Password: "primary-only"})
	defer primary.Close()
	if ResultCache(primary, config.RedisConfig{}) != primary {
		t.Fatal("default should reuse primary")
	}
	secondary := ResultCache(primary, config.RedisConfig{Addr: "secondary:6379", Password: "secondary-only"})
	defer secondary.Close()
	if primary == secondary || secondary.Options().Addr != "secondary:6379" || secondary.Options().Password != "secondary-only" || primary.Options().Password != "primary-only" {
		t.Fatal("result client not isolated")
	}
}
