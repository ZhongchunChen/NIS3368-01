package middleware

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/httpguard"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

const maxRequestURLLength = 4096

var jsonContentTypePattern = regexp.MustCompile(`(?i)^application/json(?:\s*;\s*charset=utf-8)?$`)

// SecurityHeaders applies baseline HTTP security headers aligned with
// docs/frontend/security.md (S11).
func SecurityHeaders() gin.HandlerFunc {
	return func(c *gin.Context) {
		h := c.Writer.Header()
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("X-Frame-Options", "DENY")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("Cache-Control", "no-store")
		c.Next()
	}
}

// HostAllowlist validates the HTTP Host header against an explicit allowlist
// and rejects malformed request URIs (docs/frontend/security.md S01).
func HostAllowlist(allowedHosts []string) gin.HandlerFunc {
	allowed := make(map[string]struct{}, len(allowedHosts))
	for _, h := range allowedHosts {
		trimmed := strings.ToLower(strings.TrimSpace(h))
		if trimmed != "" {
			allowed[trimmed] = struct{}{}
		}
	}

	return func(c *gin.Context) {
		host := strings.ToLower(strings.TrimSpace(c.Request.Host))
		if _, ok := allowed[host]; !ok {
			response.Forbidden(c, response.CodeInvalidHost, "request host is not allowed")
			c.Abort()
			return
		}

		if httpguard.Ambiguous(c.Request.Header, "Authorization", "Origin", "Sec-Fetch-Site", "Content-Type", "Idempotency-Key") {
			response.BadRequest(c, response.CodeInvalidParam, "ambiguous request headers")
			c.Abort()
			return
		}

		rawURL := c.Request.RequestURI
		if rawURL == "" {
			rawURL = c.Request.URL.RequestURI()
		}
		if len(rawURL) > maxRequestURLLength || !strings.HasPrefix(rawURL, "/") ||
			strings.HasPrefix(rawURL, "//") || strings.Contains(rawURL, "\\") {
			response.BadRequest(c, response.CodeInvalidURL, "invalid request URL")
			c.Abort()
			return
		}

		c.Next()
	}
}

// SameOrigin enforces same-origin browser requests on state-changing and
// generation POST endpoints (docs/frontend/security.md S02, S03).
func SameOrigin(allowedOrigins []string) gin.HandlerFunc {
	allowed := make(map[string]struct{}, len(allowedOrigins))
	for _, origin := range allowedOrigins {
		trimmed := strings.ToLower(strings.TrimSpace(origin))
		if trimmed != "" {
			allowed[trimmed] = struct{}{}
		}
	}

	return func(c *gin.Context) {
		if strings.EqualFold(strings.TrimSpace(c.GetHeader("Sec-Fetch-Site")), "cross-site") {
			response.Forbidden(c, response.CodeInvalidOrigin, "request origin is not allowed")
			c.Abort()
			return
		}

		origin := strings.ToLower(strings.TrimSpace(c.GetHeader("Origin")))
		host := strings.ToLower(strings.TrimSpace(c.Request.Host))
		if origin == "" || host == "" {
			response.Forbidden(c, response.CodeInvalidOrigin, "request origin is not allowed")
			c.Abort()
			return
		}

		if len(allowed) > 0 {
			if _, ok := allowed[origin]; !ok {
				response.Forbidden(c, response.CodeInvalidOrigin, "request origin is not allowed")
				c.Abort()
				return
			}
			// Always enforce that the Origin matches the request's own Host
			// (preventing cross-host acceptance across distinct allowlisted origins).
			if c.Request.TLS != nil {
				if origin != "https://"+host {
					response.Forbidden(c, response.CodeInvalidOrigin, "request origin is not allowed")
					c.Abort()
					return
				}
			} else if origin != "http://"+host && origin != "https://"+host {
				response.Forbidden(c, response.CodeInvalidOrigin, "request origin is not allowed")
				c.Abort()
				return
			}
			c.Next()
			return
		}

		scheme := "http"
		if c.Request.TLS != nil {
			scheme = "https"
		}
		if origin != scheme+"://"+host {
			response.Forbidden(c, response.CodeInvalidOrigin, "request origin is not allowed")
			c.Abort()
			return
		}

		c.Next()
	}
}

// DecodeStrictJSON enforces application/json Content-Type (415, S04),
// streaming body size limit (413, S07), valid UTF-8 JSON object syntax (400),
// and rejects unknown fields without echoing rejected inputs (400, S05).
// Returns true on success; on failure it writes the error response and returns false.
func DecodeStrictJSON(c *gin.Context, maxBytes int64, dst any) bool {
	ct := strings.TrimSpace(c.GetHeader("Content-Type"))
	if !jsonContentTypePattern.MatchString(ct) {
		response.UnsupportedMediaType(c, "Content-Type must be application/json")
		return false
	}

	if maxBytes <= 0 {
		maxBytes = 16 * 1024
	}
	if c.Request.ContentLength > maxBytes {
		response.PayloadTooLarge(c, "request body exceeds size limit")
		return false
	}

	limited := http.MaxBytesReader(c.Writer, c.Request.Body, maxBytes)
	raw, err := io.ReadAll(limited)
	if err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			response.PayloadTooLarge(c, "request body exceeds size limit")
			return false
		}
		response.BadRequest(c, response.CodeInvalidJSON, "failed to read request body")
		return false
	}

	if !utf8.Valid(raw) {
		response.BadRequest(c, response.CodeInvalidJSON, "request body must be valid UTF-8 JSON")
		return false
	}

	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || trimmed[0] != '{' {
		response.BadRequest(c, response.CodeInvalidJSON, "request body must be a JSON object")
		return false
	}

	if !uniqueFields(json.NewDecoder(bytes.NewReader(trimmed)), 0) {
		response.BadRequest(c, response.CodeInvalidJSON, "invalid or duplicate JSON fields")
		return false
	}
	dec := json.NewDecoder(bytes.NewReader(trimmed))
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		if strings.Contains(err.Error(), "unknown field") {
			// S05: never echo unknown field names or values back to the client.
			response.BadRequest(c, response.CodeInvalidBody, "request fields do not match the API contract")
			return false
		}
		response.BadRequest(c, response.CodeInvalidJSON, "request body is not valid JSON")
		return false
	}

	// Ensure no trailing garbage or second JSON document follows.
	var extra any
	if err := dec.Decode(&extra); err != io.EOF {
		response.BadRequest(c, response.CodeInvalidJSON, "request body must contain a single JSON object")
		return false
	}

	return true
}

// uniqueFields rejects duplicate keys (including case aliases accepted by
// encoding/json) before binding. Bound nesting independently of request size.
func uniqueFields(d *json.Decoder, depth int) bool {
	if depth > 24 {
		return false
	}
	tok, err := d.Token()
	if err != nil {
		return false
	}
	open, ok := tok.(json.Delim)
	if !ok {
		return true
	}
	if open != '{' && open != '[' {
		return false
	}
	seen := map[string]bool{}
	for d.More() {
		if open == '{' {
			key, err := d.Token()
			name, ok := key.(string)
			name = strings.ToLower(name)
			if err != nil || !ok || seen[name] {
				return false
			}
			seen[name] = true
		}
		if !uniqueFields(d, depth+1) {
			return false
		}
	}
	_, err = d.Token()
	return err == nil
}
