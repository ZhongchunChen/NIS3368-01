package handler

import (
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
	"github.com/gin-gonic/gin"
)

type captchaVerifier struct {
	site, secret string
	client       *http.Client
}

func newCaptcha() captchaVerifier {
	return captchaVerifier{os.Getenv("RECAPTCHA_SITE_KEY"), os.Getenv("RECAPTCHA_SECRET_KEY"), &http.Client{Timeout: 6 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}
}

func (h *AuthHandler) CaptchaConfig(c *gin.Context) {
	if h.images != nil {
		h.newImageChallenge(c)
		return
	}
	v := h.captcha
	if v.site == "" || v.secret == "" {
		response.ServiceUnavailable(c, "尚未配置人机验证。")
		return
	}
	response.OK(c, gin.H{"siteKey": v.site})
}

func (h *AuthHandler) checkCaptcha(c *gin.Context, token string) bool {
	if h.images != nil {
		return h.verifyImageChallenge(c, token)
	}
	v := h.captcha
	if v.site == "" || v.secret == "" {
		response.ServiceUnavailable(c, "尚未配置人机验证。")
		return false
	}
	if token == "" || len(token) > 8192 {
		response.BadRequest(c, response.CodeInvalidField, "请完成人机验证。")
		return false
	}
	form := url.Values{"secret": {v.secret}, "response": {token}}
	req, err := http.NewRequestWithContext(c.Request.Context(), http.MethodPost, "https://www.recaptcha.net/recaptcha/api/siteverify", strings.NewReader(form.Encode()))
	if err != nil {
		response.ServiceUnavailable(c, "人机验证不可用。")
		return false
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	res, err := v.client.Do(req)
	if err != nil {
		response.ServiceUnavailable(c, "无法连接人机验证服务。")
		return false
	}
	defer res.Body.Close()
	var result struct {
		Success  bool
		Hostname string
	}
	if res.StatusCode != 200 || json.NewDecoder(io.LimitReader(res.Body, 16384)).Decode(&result) != nil {
		response.ServiceUnavailable(c, "人机验证服务异常。")
		return false
	}
	host := (&url.URL{Host: c.Request.Host}).Hostname()
	if !result.Success || host == "" || !strings.EqualFold(result.Hostname, host) {
		response.Forbidden(c, response.CodeForbidden, "人机验证失败或已过期，请重试。")
		return false
	}
	return true
}

func (h *AuthHandler) ConfirmRegistration(c *gin.Context) {
	var req struct{ Token string }
	if !middleware.DecodeStrictJSON(c, h.maxJSONBodyBytes, &req) {
		return
	}
	actionResponse(c, h.auth.ConfirmRegistration(c.Request.Context(), req.Token))
}
