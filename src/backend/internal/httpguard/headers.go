// Package httpguard enforces transport rules shared by the HTTP entry points.
package httpguard

import (
	"net/http"
	"strings"
)

// Ambiguous rejects repeated fields and proxy-coalesced lists. Callers must
// only pass fields whose protocol defines a single, comma-free value.
func Ambiguous(h http.Header, names ...string) bool {
	for _, name := range names {
		v := h.Values(name)
		if len(v) > 1 || (len(v) == 1 && strings.Contains(v[0], ",")) {
			return true
		}
	}
	return false
}

// NoRedirect keeps internal credentials and request bodies on the configured
// endpoint. The caller handles the original 3xx as an upstream failure.
func NoRedirect(*http.Request, []*http.Request) error {
	return http.ErrUseLastResponse
}
