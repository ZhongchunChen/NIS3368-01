package handler

import (
	"context"
	"crypto/subtle"
	"net/http"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
	"github.com/dchest/captcha"
	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
)

// A challenge is shared across replicas and consumed atomically on the first attempt.
type challengeStore interface {
	SetNX(context.Context, string, interface{}, time.Duration) *redis.BoolCmd
	Get(context.Context, string) *redis.StringCmd
	GetDel(context.Context, string) *redis.StringCmd
}

func (h *AuthHandler) WithImageCaptcha(store challengeStore) *AuthHandler {
	h.images = store
	return h
}

func challengeKey(c *gin.Context, id string) string {
	return "jiaoliu:captcha:" + c.ClientIP() + ":" + id
}

func (h *AuthHandler) newImageChallenge(c *gin.Context) {
	id := opaque()
	digits := captcha.RandomDigits(6)
	for i := range digits {
		digits[i] += '0'
	}
	ok, err := h.images.SetNX(c.Request.Context(), challengeKey(c, id), string(digits), 3*time.Minute).Result()
	if err != nil || !ok {
		response.ServiceUnavailable(c, "暂时无法生成验证码，请稍后重试。")
		return
	}
	c.Header("Cache-Control", "no-store")
	response.OK(c, gin.H{"provider": "image", "id": id})
}

func (h *AuthHandler) CaptchaImage(c *gin.Context) {
	id := c.Param("id")
	if h.images == nil || !handle.MatchString(id) {
		c.Status(http.StatusNotFound)
		return
	}
	answer, err := h.images.Get(c.Request.Context(), challengeKey(c, id)).Result()
	if err != nil || len(answer) != 6 {
		c.Status(http.StatusNotFound)
		return
	}
	digits := []byte(answer)
	for i, d := range digits {
		if d < '0' || d > '9' {
			c.Status(http.StatusNotFound)
			return
		}
		digits[i] -= '0'
	}
	c.Header("Cache-Control", "no-store")
	c.Header("Content-Type", "image/png")
	_, _ = captcha.NewImage(id, digits, captcha.StdWidth, captcha.StdHeight).WriteTo(c.Writer)
}

func (h *AuthHandler) verifyImageChallenge(c *gin.Context, token string) bool {
	id, answer, ok := strings.Cut(token, ".")
	if !ok || !handle.MatchString(id) || len(answer) != 6 {
		response.BadRequest(c, response.CodeInvalidField, "请填写六位图片验证码。")
		return false
	}
	expected, err := h.images.GetDel(c.Request.Context(), challengeKey(c, id)).Result()
	if err != nil && err != redis.Nil {
		response.ServiceUnavailable(c, "验证码校验暂时不可用，请稍后重试。")
		return false
	}
	if err == redis.Nil || subtle.ConstantTimeCompare([]byte(expected), []byte(answer)) != 1 {
		response.Forbidden(c, response.CodeForbidden, "验证码错误或已过期，请按新图片重新输入。")
		return false
	}
	return true
}
