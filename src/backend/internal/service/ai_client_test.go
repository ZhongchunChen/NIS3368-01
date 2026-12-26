package service

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

func TestHTTPAIClient(t *testing.T) {
	if got := NewHTTPAIClient("", "tok", time.Second); got != nil {
		t.Fatalf("expected untyped nil AIClient when baseURL is empty, got %#v", got)
	}
	if got := NewHTTPAIClient("http://127.0.0.1:8000", "", time.Second); got != nil {
		t.Fatalf("expected untyped nil AIClient when internalToken is empty, got %#v", got)
	}

	var gotToken, gotReqID string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotToken = r.Header.Get("X-Internal-Token")
		gotReqID = r.Header.Get("X-Request-ID")

		switch r.URL.Path {
		case "/internal/v1/match":
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"data":{"items":[{"advisor_id":"stanford-alice-chen","level":"related","reason":"NLP match","evidence":[{"title":"Mock Language Models","year":2025}]}],"mode":"ai-semantic"}}`))
		case "/internal/v1/drafts":
			var req AIDraftRequest
			_ = json.NewDecoder(r.Body).Decode(&req)
			w.Header().Set("Content-Type", "application/json")
			if req.AdvisorID == "missing-prof" {
				w.WriteHeader(http.StatusNotFound)
				_, _ = w.Write([]byte(`{"error":{"code":"advisor_not_found","message":"missing"}}`))
				return
			}
			_, _ = w.Write([]byte(`{"data":{"advisor_id":"stanford-alice-chen","template_id":"first_contact","subject":"Fall 2027 PhD inquiry","body":"Dear Professor Chen,\n\nHello.","missing_fields":["target_program"],"mode":"ai-template"}}`))
		default:
			w.WriteHeader(http.StatusServiceUnavailable)
		}
	}))
	defer srv.Close()

	client := NewHTTPAIClient(srv.URL, "secret-token", 2*time.Second)

	matchRes, err := client.Match(context.Background(), AIMatchRequest{
		SnapshotDate: "2026-12-07",
		Direction:    "NLP",
		RequestID:    "req-test-1",
	})
	if err != nil {
		t.Fatalf("Match: %v", err)
	}
	if gotToken != "secret-token" || gotReqID != "req-test-1" {
		t.Errorf("headers = (%q, %q), want (secret-token, req-test-1)", gotToken, gotReqID)
	}
	if len(matchRes.Items) != 1 || matchRes.Items[0].AdvisorID != "stanford-alice-chen" {
		t.Errorf("unexpected match response: %+v", matchRes)
	}

	draftRes, err := client.CreateDraft(context.Background(), AIDraftRequest{
		SnapshotDate: "2026-12-07",
		AdvisorID:    "stanford-alice-chen",
		Variant:      1,
		RequestID:    "req-test-2",
	})
	if err != nil {
		t.Fatalf("CreateDraft: %v", err)
	}
	if gotReqID != "req-test-2" || draftRes.TemplateID != "first_contact" {
		t.Errorf("unexpected draft response: %+v", draftRes)
	}

	_, err = client.CreateDraft(context.Background(), AIDraftRequest{
		SnapshotDate: "2026-12-07",
		AdvisorID:    "missing-prof",
	})
	if !errors.Is(err, ErrAdvisorNotFound) {
		t.Errorf("missing advisor err = %v, want ErrAdvisorNotFound", err)
	}

	// Timeout returns ErrAIUnavailable
	slowSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(120 * time.Millisecond)
		w.WriteHeader(http.StatusOK)
	}))
	defer slowSrv.Close()
	fastClient := NewHTTPAIClient(slowSrv.URL, "secret-token", 30*time.Millisecond)
	if _, err := fastClient.Match(context.Background(), AIMatchRequest{SnapshotDate: "2026-12-07", Direction: "NLP"}); !errors.Is(err, ErrAIUnavailable) {
		t.Errorf("timeout err = %v, want ErrAIUnavailable", err)
	}
}

type stubAIClient struct {
	matchFn func(ctx context.Context, req AIMatchRequest) (AIMatchResponse, error)
	draftFn func(ctx context.Context, req AIDraftRequest) (AIDraftResponse, error)
}

func (s *stubAIClient) Match(ctx context.Context, req AIMatchRequest) (AIMatchResponse, error) {
	if s.matchFn != nil {
		return s.matchFn(ctx, req)
	}
	return AIMatchResponse{}, ErrAIUnavailable
}

func (s *stubAIClient) CreateDraft(ctx context.Context, req AIDraftRequest) (AIDraftResponse, error) {
	if s.draftFn != nil {
		return s.draftFn(ctx, req)
	}
	return AIDraftResponse{}, ErrAIUnavailable
}

func TestMatchAndDraftServicesWithAIAndFallback(t *testing.T) {
	ctx := context.Background()

	t.Run("MatchService uses AI semantic match and filters hallucinated advisor IDs", func(t *testing.T) {
		matchSvc, _ := seedGenerationServices()
		matchSvc.WithAIClient(&stubAIClient{
			matchFn: func(_ context.Context, req AIMatchRequest) (AIMatchResponse, error) {
				if req.RequestID != "req-ai-match" {
					t.Errorf("RequestID = %q, want req-ai-match", req.RequestID)
				}
				return AIMatchResponse{
					Mode: "ai-semantic",
					Items: []AIMatchItem{
						{
							AdvisorID: "stanford-alice-chen",
							Level:     "related",
							Reason:    "Strong semantic fit on NLP.",
							Evidence:  []MatchEvidenceDTO{{Title: "Mock Language Models", Year: 2025}},
						},
						{
							AdvisorID: "hallucinated-advisor-999",
							Level:     "related",
							Reason:    "Invented",
						},
					},
				}, nil
			},
		}, nil)

		res, err := matchSvc.MatchProfile(ctx, MatchInput{
			Direction: "natural language processing",
			RequestID: "req-ai-match",
		})
		if err != nil {
			t.Fatalf("MatchProfile: %v", err)
		}
		if res.Mode != MatchModeAISemantic || len(res.Items) != 1 {
			t.Fatalf("unexpected AI match result: %+v", res)
		}
		if res.Items[0].Advisor.ID != "stanford-alice-chen" || res.Items[0].Advisor.School != "Stanford University" {
			t.Errorf("advisor not hydrated from MySQL: %+v", res.Items[0].Advisor)
		}
	})

	t.Run("MatchService falls back cleanly to snapshot-keywords when AI is down", func(t *testing.T) {
		matchSvc, _ := seedGenerationServices()
		matchSvc.WithAIClient(&stubAIClient{
			matchFn: func(_ context.Context, _ AIMatchRequest) (AIMatchResponse, error) {
				return AIMatchResponse{}, ErrAIUnavailable
			},
		}, nil)

		res, err := matchSvc.MatchProfile(ctx, MatchInput{Direction: "natural language processing"})
		if err != nil {
			t.Fatalf("MatchProfile fallback: %v", err)
		}
		if res.Mode != MatchModeSnapshotKeywords || len(res.Items) != 1 {
			t.Fatalf("expected snapshot-keywords fallback, got %+v", res)
		}
	})

	t.Run("DraftService uses AI template, sanitizes subject, and enforces advisor_title for non-professor", func(t *testing.T) {
		_, draftSvc := seedGenerationServices()
		draftSvc.WithAIClient(&stubAIClient{
			draftFn: func(_ context.Context, req AIDraftRequest) (AIDraftResponse, error) {
				return AIDraftResponse{
					AdvisorID:     req.AdvisorID,
					TemplateID:    TemplateExploratoryFit,
					Subject:       "PhD fit enquiry\r\n— robotics",
					Body:          "Dear [Confirm title] Wang,\n\nHello.\n\nBest regards,\n[Your name]",
					MissingFields: []string{"your_name"},
					Mode:          DraftModeAITemplate,
				}, nil
			},
		}, nil)

		res, err := draftSvc.CreateDraft(ctx, DraftInput{
			AdvisorID:  "mit-carol-wang",
			Experience: "Robotic control",
			Variant:    2,
		})
		if err != nil {
			t.Fatalf("CreateDraft AI: %v", err)
		}
		if res.Mode != DraftModeAITemplate || res.TemplateID != TemplateExploratoryFit {
			t.Fatalf("unexpected draft result: %+v", res)
		}
		if strings.ContainsAny(res.Subject, "\r\n") {
			t.Errorf("subject must be single-line: %q", res.Subject)
		}
		hasAdvisorTitle := false
		for _, f := range res.MissingFields {
			if f == "advisor_title" {
				hasAdvisorTitle = true
			}
		}
		if !hasAdvisorTitle {
			t.Errorf("non-professor draft missing advisor_title in missingFields: %v", res.MissingFields)
		}
	})

	t.Run("DraftService falls back cleanly to verified-template when AI is down", func(t *testing.T) {
		_, draftSvc := seedGenerationServices()
		draftSvc.WithAIClient(&stubAIClient{
			draftFn: func(_ context.Context, _ AIDraftRequest) (AIDraftResponse, error) {
				return AIDraftResponse{}, ErrAIUnavailable
			},
		}, nil)

		res, err := draftSvc.CreateDraft(ctx, DraftInput{
			AdvisorID:  "stanford-alice-chen",
			Experience: "Quantization research.",
			Variant:    1,
		})
		if err != nil {
			t.Fatalf("CreateDraft fallback: %v", err)
		}
		if res.Mode != DraftModeVerifiedTemplate || !strings.Contains(res.Body, "Dear Professor Chen,") {
			t.Fatalf("expected verified-template fallback, got %+v", res)
		}
	})

	t.Run("DraftService falls back to verified-template when AI returns 404 for a verified MySQL advisor", func(t *testing.T) {
		_, draftSvc := seedGenerationServices()
		draftSvc.WithAIClient(&stubAIClient{
			draftFn: func(_ context.Context, _ AIDraftRequest) (AIDraftResponse, error) {
				return AIDraftResponse{}, ErrAdvisorNotFound
			},
		}, nil)

		res, err := draftSvc.CreateDraft(ctx, DraftInput{
			AdvisorID:  "stanford-alice-chen",
			Experience: "Quantization research.",
			Variant:    1,
		})
		if err != nil {
			t.Fatalf("CreateDraft AI-404 fallback err = %v, want verified-template fallback", err)
		}
		if res.Mode != DraftModeVerifiedTemplate || !strings.Contains(res.Body, "Dear Professor Chen,") {
			t.Fatalf("expected verified-template fallback, got %+v", res)
		}
	})

	t.Run("DraftService returns ErrAdvisorNotFound without calling AI for unknown advisor", func(t *testing.T) {
		_, draftSvc := seedGenerationServices()
		aiCalled := false
		draftSvc.WithAIClient(&stubAIClient{
			draftFn: func(_ context.Context, _ AIDraftRequest) (AIDraftResponse, error) {
				aiCalled = true
				return AIDraftResponse{}, nil
			},
		}, nil)

		if _, err := draftSvc.CreateDraft(ctx, DraftInput{AdvisorID: "nonexistent-prof"}); !errors.Is(err, ErrAdvisorNotFound) {
			t.Errorf("err = %v, want ErrAdvisorNotFound", err)
		}
		if aiCalled {
			t.Error("AI client should not be invoked for non-existent advisor")
		}
	})
}

func TestReleasedDraftNeedsNoLiveRows(t *testing.T) {
	dto := &model.AdvisorDTO{ID: "alice", Name: "Alice Doe", School: "Test", Papers: []model.AdvisorPaperDTO{{Title: "Withdrawn", Kind: "other"}, {Title: "Current", Kind: "published", Year: 2026}}}
	input := DraftInput{AdvisorID: "alice", SnapshotDate: "2026-12-07", Published: dto, Release: strings.Repeat("a", 32), OfficialTitle: "Professor"}
	svc := NewDraftService(nil, nil)
	svc.WithAIClient(&stubAIClient{draftFn: func(_ context.Context, req AIDraftRequest) (AIDraftResponse, error) {
		if req.Profile == nil || req.Profile.Release != input.Release || len(req.Profile.Works) != 1 || req.Profile.Works[0].Title != "Current" {
			t.Fatal(req.Profile)
		}
		return AIDraftResponse{AdvisorID: "bob", Subject: "Incorrect", Body: "Wrong person"}, nil
	}}, nil)
	draft, err := svc.CreateDraft(context.Background(), input)
	if err != nil || draft.Mode != DraftModeVerifiedTemplate || !strings.Contains(draft.Body, "Professor Doe") {
		t.Fatal(draft, err)
	}
}

func TestV2BudgetAndSaturation(t *testing.T) {
	started := make(chan struct{}, 1)
	unblock := make(chan struct{})
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ms, err := strconv.Atoi(r.Header.Get("X-AI-Budget-Ms"))
		if err != nil || ms < 1 || ms > 1500 || r.Header.Get("X-Request-ID") != "test-request" {
			t.Error("invalid deadline or request id")
		}
		started <- struct{}{}
		<-unblock
		w.Write([]byte(`{"data":{"release":"r","hits":{"cs__a":0.5}}}`))
	}))
	defer srv.Close()
	defer close(unblock)
	client := NewBoundedHTTPAIClient(srv.URL, "test", 3*time.Second, 1).(*HTTPAIClient)
	ctx, cancel := context.WithTimeout(context.Background(), 1500*time.Millisecond)
	defer cancel()
	result := make(chan error, 1)
	go func() {
		_, err := client.RecallV2(ctx, "r", "robotics", []string{"cs__a"}, nil, "test-request")
		result <- err
	}()
	select {
	case <-started:
	case <-ctx.Done():
		t.Fatal("request did not reach server")
	}
	if _, err := client.CreateDraft(ctx, AIDraftRequest{}); !errors.Is(err, ErrAIUnavailable) {
		t.Fatal("expected immediate overload fallback")
	}
	unblock <- struct{}{}
	if err := <-result; err != nil {
		t.Fatal(err)
	}
	if len(client.slots) != 0 {
		t.Fatal("leaked AI slot")
	}
}

func TestAIRejectsRedirects(t *testing.T) {
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Error("unexpected second HTTP request")
		w.WriteHeader(http.StatusBadGateway)
	}))
	defer other.Close()
	for _, code := range []int{301, 302, 303, 307, 308} {
		t.Run(strconv.Itoa(code), func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				http.Redirect(w, r, other.URL, code)
			}))
			defer server.Close()
			client := NewHTTPAIClient(server.URL, "test-only", 2*time.Second)
			if _, err := client.Match(context.Background(), AIMatchRequest{Direction: "NLP"}); !errors.Is(err, ErrAIUnavailable) {
				t.Fatalf("expected AI unavailable, got %v", err)
			}
		})
	}
}
