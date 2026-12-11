package handler

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

func TestValidateAllowedParams_MalformedQueryStrings(t *testing.T) {
	r := setupCatalogTestRouter()

	cases := []struct {
		name     string
		target   string
		wantCode string
	}{
		{
			name:     "malformed percent encoding on unknown param rejected with 400",
			target:   "/api/v1/filters?unexpected=%ZZ",
			wantCode: response.CodeInvalidParam,
		},
		{
			name:     "malformed percent encoding on allowed param rejected with 400",
			target:   "/api/v1/filters?snapshot_date=%2",
			wantCode: response.CodeInvalidParam,
		},
		{
			name:     "semicolon delimiter smuggling rejected with 400",
			target:   "/api/v1/filters?snapshot_date=2026-12-07;unexpected=1",
			wantCode: response.CodeInvalidParam,
		},
		{
			name:     "well-formed unknown param rejected with unknown_parameter",
			target:   "/api/v1/filters?unexpected=1",
			wantCode: response.CodeUnknownParam,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.target, nil))
			if rec.Code != http.StatusBadRequest {
				t.Fatalf("GET %s status = %d, want 400 (body=%s)", tc.target, rec.Code, rec.Body.String())
			}
			var env response.ErrorEnvelope
			if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
				t.Fatalf("unmarshal: %v", err)
			}
			if env.Error.Code != tc.wantCode {
				t.Errorf("error.code = %q, want %q", env.Error.Code, tc.wantCode)
			}
		})
	}
}
