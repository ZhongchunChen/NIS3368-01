package middleware

import (
	"encoding/json"
	"fmt"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestRequestLogPrivacy(t *testing.T) {
	core, logs := observer.New(zap.InfoLevel)
	r := gin.New()
	r.Use(Logger(zap.New(core)), Recovery(zap.New(core)))
	r.GET("/test/:id", func(c *gin.Context) { panic("secret") })
	req := httptest.NewRequest("GET", "/test/secret?q=secret", nil)
	req.RemoteAddr = "192.0.2.7:345"
	r.ServeHTTP(httptest.NewRecorder(), req)
	if logs.Len() != 2 {
		t.Fatal(logs.Len())
	}
	for _, entry := range logs.All() {
		s := fmt.Sprint(entry.ContextMap())
		if strings.Contains(s, "secret") || strings.Contains(s, "192.0.2.7") {
			t.Fatal(s)
		}
	}
}

func TestDuplicateNestedInput(t *testing.T) {
	for raw, want := range map[string]bool{`{"weights":{"semantic":1,"Semantic":2}}`: false, `{"items":[{"a":1},{"a":2}]}`: true, `{"items":[{"a":1,"a":2}]}`: false} {
		if uniqueFields(json.NewDecoder(strings.NewReader(raw)), 0) != want {
			t.Fatal(raw)
		}
	}
}
