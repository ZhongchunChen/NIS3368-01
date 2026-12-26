package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"image/png"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
)

type testChallenges struct {
	key, value string
	ttl        time.Duration
	err        error
}

func (s *testChallenges) SetNX(_ context.Context, key string, value any, ttl time.Duration) *redis.BoolCmd {
	s.key, s.value, s.ttl = key, value.(string), ttl
	return redis.NewBoolResult(true, s.err)
}

func (s *testChallenges) Get(_ context.Context, key string) *redis.StringCmd {
	if key != s.key || s.value == "" {
		return redis.NewStringResult("", redis.Nil)
	}
	return redis.NewStringResult(s.value, s.err)
}

func (s *testChallenges) GetDel(ctx context.Context, key string) *redis.StringCmd {
	result := s.Get(ctx, key)
	if result.Err() == nil {
		s.value = ""
	}
	return result
}

func TestImageChallenge(t *testing.T) {
	store := &testChallenges{}
	h := NewAuthHandler(nil, 16384).WithImageCaptcha(store)
	request := func() (*gin.Context, *httptest.ResponseRecorder) {
		w := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(w)
		c.Request = httptest.NewRequest("GET", "/", nil)
		return c, w
	}
	issue := func() string {
		c, w := request()
		h.CaptchaConfig(c)
		var reply struct{ Data map[string]string }
		if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil {
			t.Fatal(err)
		}
		if w.Code != 200 || len(reply.Data) != 2 || reply.Data["provider"] != "image" ||
			!handle.MatchString(reply.Data["id"]) || len(store.value) != 6 ||
			store.ttl != 3*time.Minute || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("unexpected challenge configuration")
		}
		return reply.Data["id"]
	}
	id := issue()
	c, w := request()
	c.Params = gin.Params{{Key: "id", Value: id}}
	h.CaptchaImage(c)
	if _, err := png.Decode(bytes.NewReader(w.Body.Bytes())); err != nil {
		t.Fatal(err)
	}
	verify := func(token string, want bool) {
		c, _ := request()
		if h.checkCaptcha(c, token) != want {
			t.Fatalf("verification should be %v", want)
		}
	}
	answer := id + "." + store.value
	verify(answer, true)
	verify(answer, false)
	id = issue()
	answer = id + "." + store.value
	verify(id+".xxxxxx", false)
	verify(answer, false)
	id = issue()
	c, _ = request()
	c.Request.RemoteAddr = "192.0.2.4:8888"
	if h.checkCaptcha(c, id+"."+store.value) {
		t.Fatal("challenge accepted for a different client")
	}
	store.err = errors.New("store offline")
	verify(id+"."+store.value, false)
	c, w = request()
	h.CaptchaConfig(c)
	if w.Code != 503 || strings.Contains(w.Body.String(), "store offline") {
		t.Fatal("store failure should return a generic error")
	}
}
