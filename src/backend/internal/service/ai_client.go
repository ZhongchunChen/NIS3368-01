package service

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/httpguard"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/telemetry"
)

const (
	DefaultAITimeout       = 8 * time.Second
	maxAIResponseBodyBytes = 2 * 1024 * 1024 // 2 MiB safety cap on internal AI responses
	internalTokenHeader    = "X-Internal-Token"
	requestIDHeader        = "X-Request-ID"
)

// ErrAIUnavailable indicates the internal Python AI microservice could not serve
// a valid response (network error, timeout, 5xx, auth error, or malformed payload).
var ErrAIUnavailable = errors.New("ai service unavailable")

// AIClient defines the unidirectional Go -> Python AI microservice contract.
type AIClient interface {
	Match(ctx context.Context, req AIMatchRequest) (AIMatchResponse, error)
	CreateDraft(ctx context.Context, req AIDraftRequest) (AIDraftResponse, error)
}

// AIMatchRequest mirrors ai/app/schemas.py MatchRequest.
type AIMatchRequest struct {
	SnapshotDate string `json:"snapshot_date"`
	Direction    string `json:"direction"`
	Summary      string `json:"summary"`
	TopK         int    `json:"top_k"`
	RequestID    string `json:"-"`
}

// AIMatchItem mirrors ai/app/schemas.py MatchCandidateItem.
type AIMatchItem struct {
	AdvisorID string             `json:"advisor_id"`
	Level     string             `json:"level"`
	Reason    string             `json:"reason"`
	Evidence  []MatchEvidenceDTO `json:"evidence"`
}

// AIMatchResponse mirrors ai/app/schemas.py MatchResponse.
type AIMatchResponse struct {
	Items []AIMatchItem `json:"items"`
	Mode  string        `json:"mode"`
}

// ReleaseProfile contains only server-selected evidence. Never accept this from a browser.
type ReleaseProfile struct {
	Release  string         `json:"release"`
	Name     string         `json:"name"`
	Title    string         `json:"title"`
	School   string         `json:"school"`
	Research string         `json:"research"`
	Works    []ReleasedWork `json:"works"`
}

type ReleasedWork struct {
	Title string `json:"title"`
	Year  int    `json:"year"`
	Kind  string `json:"kind"`
}

// AIDraftRequest mirrors ai/app/schemas.py DraftRequest.
type AIDraftRequest struct {
	Profile      *ReleaseProfile `json:"profile,omitempty"`
	SnapshotDate string          `json:"snapshot_date"`
	AdvisorID    string          `json:"advisor_id"`
	Experience   string          `json:"experience"`
	Variant      int             `json:"variant"`
	TemplateID   string          `json:"template_id,omitempty"`
	CVAttached   bool            `json:"cv_attached"`
	RequestID    string          `json:"-"`
}

// AIDraftResponse mirrors ai/app/schemas.py DraftResponse.
type AIDraftResponse struct {
	AdvisorID     string   `json:"advisor_id"`
	TemplateID    string   `json:"template_id"`
	Subject       string   `json:"subject"`
	Body          string   `json:"body"`
	MissingFields []string `json:"missing_fields"`
	Mode          string   `json:"mode"`
}

// HTTPAIClient communicates with the internal FastAPI AI microservice over HTTP/JSON.
type HTTPAIClient struct {
	Traffic       *telemetry.Counter
	baseURL       string
	internalToken string
	httpClient    *http.Client
	slots         chan struct{}
}

// NewHTTPAIClient returns an internal AI HTTP client, or an untyped nil AIClient
// when baseURL or internalToken is unset (disabling AI calls cleanly in local/offline runs).
func NewHTTPAIClient(baseURL, internalToken string, timeout time.Duration) AIClient {
	return NewBoundedHTTPAIClient(baseURL, internalToken, timeout, 8)
}

// NewBoundedHTTPAIClient shares one in-flight limit across matching and drafting.
func NewBoundedHTTPAIClient(baseURL, internalToken string, timeout time.Duration, maxInFlight int) AIClient {
	base := strings.TrimRight(strings.TrimSpace(baseURL), "/")
	token := strings.TrimSpace(internalToken)
	if base == "" || token == "" {
		return nil
	}
	if timeout <= 0 {
		timeout = DefaultAITimeout
	}
	if maxInFlight <= 0 {
		maxInFlight = 8
	}
	return &HTTPAIClient{
		slots:         make(chan struct{}, maxInFlight),
		baseURL:       base,
		internalToken: token,
		httpClient:    &http.Client{Timeout: timeout, CheckRedirect: httpguard.NoRedirect},
	}
}

func (c *HTTPAIClient) Match(ctx context.Context, req AIMatchRequest) (AIMatchResponse, error) {
	if req.TopK <= 0 {
		req.TopK = 5
	}
	var out AIMatchResponse
	if err := c.postJSON(ctx, "/internal/v1/match", req.RequestID, req, &out); err != nil {
		return AIMatchResponse{}, err
	}
	return out, nil
}

func (c *HTTPAIClient) CreateDraft(ctx context.Context, req AIDraftRequest) (AIDraftResponse, error) {
	if req.Variant == 0 {
		req.Variant = 1
	}
	var out AIDraftResponse
	path := "/internal/v1/drafts"
	if req.Profile != nil {
		path = "/internal/v2/drafts"
	}
	if err := c.postJSON(ctx, path, req.RequestID, req, &out); err != nil {
		return AIDraftResponse{}, err
	}
	return out, nil
}

type aiSuccessEnvelope struct {
	Data json.RawMessage `json:"data"`
}

type aiErrorEnvelope struct {
	Error struct {
		Code    string `json:"code"`
		Message string `json:"message"`
	} `json:"error"`
}

func (c *HTTPAIClient) postJSON(ctx context.Context, path, requestID string, body any, dst any) (result error) {
	if c == nil {
		return ErrAIUnavailable
	}

	started := time.Now()
	status := http.StatusServiceUnavailable
	defer func() {
		if result != nil && status == http.StatusOK {
			status = http.StatusBadGateway
		}
		c.Traffic.Record(status, time.Since(started))
	}()
	// Bound outbound work without queuing user profiles in memory.
	select {
	case c.slots <- struct{}{}:
		defer func() { <-c.slots }()
	default:
		return ErrAIUnavailable
	}
	rawReq, err := json.Marshal(body)
	if err != nil {
		return fmt.Errorf("%w: marshal request: %v", ErrAIUnavailable, err)
	}

	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+path, bytes.NewReader(rawReq))
	if err != nil {
		return fmt.Errorf("%w: build request: %v", ErrAIUnavailable, err)
	}
	httpReq.Header.Set("Content-Type", "application/json")
	httpReq.Header.Set("Accept", "application/json")
	if strings.HasPrefix(path, "/internal/v2/") {
		budget := c.httpClient.Timeout
		if end, ok := ctx.Deadline(); ok {
			budget = min(budget, time.Until(end))
		}
		if budget < time.Millisecond {
			return ErrAIUnavailable
		}
		httpReq.Header.Set("X-AI-Budget-Ms", strconv.FormatInt(budget.Milliseconds(), 10))
	}
	httpReq.Header.Set(internalTokenHeader, c.internalToken)
	if strings.TrimSpace(requestID) != "" {
		httpReq.Header.Set(requestIDHeader, strings.TrimSpace(requestID))
	}

	resp, err := c.httpClient.Do(httpReq)
	if err != nil {
		return fmt.Errorf("%w: %v", ErrAIUnavailable, err)
	}
	defer resp.Body.Close()
	status = resp.StatusCode

	rawResp, err := io.ReadAll(io.LimitReader(resp.Body, maxAIResponseBodyBytes+1))
	if err != nil {
		return fmt.Errorf("%w: read response: %v", ErrAIUnavailable, err)
	}
	if len(rawResp) > maxAIResponseBodyBytes {
		return fmt.Errorf("%w: response exceeded max size", ErrAIUnavailable)
	}

	if resp.StatusCode != http.StatusOK {
		var errEnv aiErrorEnvelope
		_ = json.Unmarshal(rawResp, &errEnv)
		if resp.StatusCode == http.StatusNotFound && errEnv.Error.Code == "advisor_not_found" {
			return ErrAdvisorNotFound
		}
		return fmt.Errorf("%w: status=%d code=%s", ErrAIUnavailable, resp.StatusCode, errEnv.Error.Code)
	}

	var env aiSuccessEnvelope
	if err := json.Unmarshal(rawResp, &env); err != nil {
		return fmt.Errorf("%w: decode envelope: %v", ErrAIUnavailable, err)
	}
	if len(env.Data) == 0 || string(env.Data) == "null" {
		return fmt.Errorf("%w: missing data field", ErrAIUnavailable)
	}
	if err := json.Unmarshal(env.Data, dst); err != nil {
		return fmt.Errorf("%w: decode data: %v", ErrAIUnavailable, err)
	}
	return nil
}

// RecallV2 never broadens the eligibility set provided by the caller.
func (c *HTTPAIClient) RecallV2(ctx context.Context, release, text string, ids []string, snapshots map[string]string, requestID string) (map[string]float64, error) {
	var out struct {
		Release string
		Hits    map[string]float64
	}
	err := c.postJSON(ctx, "/internal/v2/recall", requestID, map[string]any{"release": release, "text": text, "ids": ids, "snapshots": snapshots}, &out)
	if err != nil || out.Release != release || len(out.Hits) > 100 {
		return nil, ErrAIUnavailable
	}
	return out.Hits, nil
}
func (c *HTTPAIClient) ExplainV2(ctx context.Context, text string, evidence map[string]string, requestID string) map[string]string {
	var out map[string]string
	if c.postJSON(ctx, "/internal/v2/explain", requestID, map[string]any{"text": text, "evidence": evidence}, &out) != nil {
		return nil
	}
	return out
}
