package handler

import (
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
)

func TestReleaseDraftUsesValidatedCSAppointment(t *testing.T) {
	h := fixtureV2()
	h.Generation = NewGenerationHandler(nil, service.NewDraftService(nil, nil), 16384)
	h.Source.(fakeRelease).cat.Date = "2026-12-07"
	g := gin.New()
	g.POST("/", h.Template)
	for _, tc := range []struct {
		release string
		status  int
	}{{"old", 409}, {"test", 200}} {
		w := httptest.NewRecorder()
		req := httptest.NewRequest("POST", "/", strings.NewReader(`{"appointmentId":"cs__a","releaseId":"`+tc.release+`","variant":1,"useAI":true}`))
		req.Header.Set("Content-Type", "application/json")
		g.ServeHTTP(w, req)
		if w.Code != tc.status || (w.Code == 200 && !strings.Contains(w.Body.String(), `"advisorId":"cs__a"`)) {
			t.Fatal(w.Code, w.Body.String())
		}
	}
}
