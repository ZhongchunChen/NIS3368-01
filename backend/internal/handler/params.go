package handler

import (
	"fmt"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

const (
	DefaultPageSize = 30
	MaxPageSize     = 50
)

var (
	keySlugPattern = regexp.MustCompile(`^[a-z0-9_-]{1,64}$`)
	pagePattern    = regexp.MustCompile(`^[1-9]\d{0,3}$`)
)

// ValidateAllowedParams parses RawQuery strictly (rejecting malformed percent
// encodings or semicolon delimiters with 400 invalid_parameter) and rejects any
// query parameter not in the allowlist with 400 unknown_parameter.
func ValidateAllowedParams(c *gin.Context, allowed ...string) bool {
	values, err := url.ParseQuery(c.Request.URL.RawQuery)
	if err != nil {
		response.BadRequest(c, response.CodeInvalidParam, "malformed query string")
		return false
	}
	set := make(map[string]struct{}, len(allowed))
	for _, k := range allowed {
		set[k] = struct{}{}
	}
	for key := range values {
		if _, ok := set[key]; !ok {
			response.BadRequest(c, response.CodeUnknownParam, "request contains an undefined query parameter")
			return false
		}
	}
	return true
}

// SingleParam extracts at most one value for a query parameter. Duplicate
// submissions return 400 invalid_parameter.
func SingleParam(c *gin.Context, name string) (string, bool) {
	vals := c.Request.URL.Query()[name]
	if len(vals) == 0 {
		return "", true
	}
	if len(vals) > 1 {
		response.BadRequest(c, response.CodeInvalidParam, fmt.Sprintf("%s must not be repeated", name))
		return "", false
	}
	return vals[0], true
}

// ParsePage parses an optional 1-based page number (`1..9999`).
func ParsePage(c *gin.Context, defaultPage int) (int, bool) {
	raw, ok := SingleParam(c, "page")
	if !ok {
		return 0, false
	}
	if raw == "" {
		return defaultPage, true
	}
	if !pagePattern.MatchString(raw) {
		response.BadRequest(c, response.CodeInvalidParam, "invalid page parameter")
		return 0, false
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n < 1 {
		response.BadRequest(c, response.CodeInvalidParam, "invalid page parameter")
		return 0, false
	}
	return n, true
}

// ParsePageSize parses an optional page_size strictly bounded to [1, maxSize].
func ParsePageSize(c *gin.Context, defaultSize, maxSize int) (int, bool) {
	raw, ok := SingleParam(c, "page_size")
	if !ok {
		return 0, false
	}
	if raw == "" {
		return defaultSize, true
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n < 1 || n > maxSize {
		response.BadRequest(c, response.CodeInvalidParam, fmt.Sprintf("page_size must be between 1 and %d", maxSize))
		return 0, false
	}
	return n, true
}

// ValidateText checks UTF-8 validity, rune length limit, and rejects control
// characters (allowing \r, \n, \t only when singleLine is false).
func ValidateText(c *gin.Context, raw, name string, maxRunes int, singleLine bool) (string, bool) {
	if !utf8.ValidString(raw) || utf8.RuneCountInString(raw) > maxRunes {
		response.BadRequest(c, response.CodeInvalidField, fmt.Sprintf("%s must be text of at most %d characters", name, maxRunes))
		return "", false
	}
	for _, r := range raw {
		if unicode.IsControl(r) {
			if !singleLine && (r == '\r' || r == '\n' || r == '\t') {
				continue
			}
			response.BadRequest(c, response.CodeInvalidField, fmt.Sprintf("%s contains invalid control characters", name))
			return "", false
		}
	}
	return strings.TrimSpace(raw), true
}

// IsValidSlug checks whether id/key matches ^[a-z0-9_-]{1,64}$.
func IsValidSlug(val string) bool {
	return keySlugPattern.MatchString(val)
}
