package handler

import (
	"cmp"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type profile struct {
	Release     string        `json:"releaseId"`
	Disciplines []string      `json:"disciplineIds"`
	Filters     filters       `json:"filters"`
	Direction   string        `json:"direction"`
	Summary     string        `json:"summary"`
	Preferences r.Preferences `json:"preferences"`
	Weights     r.Weights     `json:"weights"`
}

type reorder struct {
	ID      string    `json:"matchId"`
	Page    int       `json:"page"`
	Weights r.Weights `json:"weights"`
}

type candidate struct {
	ID     string
	Values r.Values
	Reason string `json:",omitempty"`
}

type session struct {
	TopicP95            *float64 `json:",omitempty"`
	Subjects            []string
	Disabled            []string
	ID, Release, Mode   string
	Expires             int64
	Filtered, Evaluated int
	Rows                []candidate
}

type ranked struct {
	candidate
	r.Result
}

func rank(rows []candidate, dir *directory, weights r.Weights, mode string) []ranked {
	out := make([]ranked, 0, len(rows))
	for _, row := range rows {
		e := dir.ByID[row.ID]
		if e == nil {
			continue
		}
		if result, ok := dir.engines[e.Discipline].Score(row.Values, weights, mode); ok {
			out = append(out, ranked{row, result})
		}
	}
	slices.SortFunc(out, func(a, b ranked) int {
		return cmp.Or(cmp.Compare(b.Score, a.Score), cmp.Compare(b.Values[0], a.Values[0]), cmp.Compare(a.ID, b.ID))
	})
	seen := map[string]bool{}
	return slices.DeleteFunc(out, func(row ranked) bool {
		id := dir.ByID[row.ID].PersonID
		if id == "" {
			return false
		}
		if seen[id] {
			return true
		}
		seen[id] = true
		return false
	})
}

func evidence(e *d.Entry) string {
	if strings.TrimSpace(e.Research) != "" {
		return string([]rune(e.Research)[:min(450, len([]rune(e.Research)))])
	}
	for _, p := range e.Advisor.Papers {
		if p.Kind != "other" && !p.CitationOnly && strings.TrimSpace(p.Title) != "" {
			return p.Title
		}
	}
	// Biology vectors also include the public facets, in addition to research and titles.
	if e.Bio != nil {
		for _, kind := range d.BioFacetKinds {
			if values := e.Bio.Facets[kind]; len(values) > 0 {
				return values[0]
			}
		}
	}
	return ""
}

func (s session) scoringDirectory(dir *directory) *directory {
	if s.TopicP95 == nil {
		return dir
	}
	copyDir := *dir
	copyDir.engines = maps.Clone(dir.engines)
	engine := *dir.engines[d.Micro]
	engine.P95 = slices.Clone(engine.P95)
	engine.P95[2] = *s.TopicP95
	copyDir.engines[d.Micro] = &engine
	return &copyDir
}

func (s session) respond(c *gin.Context, dir *directory, w r.Weights, page int) {
	if s.Release != dir.ID {
		response.Conflict(c, "release changed")
		return
	}
	for _, id := range s.Subjects {
		if dir.engines[id] == nil {
			response.Conflict(c, "discipline availability changed")
			return
		}
	}
	metrics := dir.registry.ForSubjects(s.Subjects).Metrics()
	if !w.ValidFor(metrics) {
		bad(c)
		return
	}
	w = dir.registry.ComparableWeights(s.Subjects, w)
	for _, key := range s.Disabled {
		w[key] = 0
	}
	if !w.ValidFor(metrics) {
		bad(c)
		return
	}
	if (w["semantic"] == 0) != (s.Mode == "structured") {
		response.Conflict(c, "new recall required")
		return
	}
	stats := middleware.TrackMatch(c)
	stats.Eligible, stats.Candidates, stats.Evaluated = s.Filtered, len(s.Rows), s.Evaluated
	stats.Semantic, stats.Keywords = s.Mode == "semantic", s.Mode == "keywords"
	start := time.Now()
	rankedRows := rank(s.Rows, s.scoringDirectory(dir), w, s.Mode)
	stats.Score += time.Since(start)
	stats.Returned = len(rankedRows)
	items := []gin.H{}
	for _, row := range pageOf(rankedRows, page, 30) {
		e := dir.ByID[row.ID]
		if e == nil {
			response.Conflict(c, "unknown appointment")
			return
		}
		item := dir.public(e, false)
		item["matchScore"] = row.Score
		item["coverage"] = row.Coverage
		item["scoreBreakdown"] = row.Parts
		item["evidence"] = evidence(e)
		item["reason"] = row.Reason
		items = append(items, item)
	}
	evaluated := s.Evaluated
	if evaluated == 0 {
		evaluated = len(s.Rows)
	} // Compatible with sessions created before this counter.
	response.OK(c, gin.H{
		"items": items, "page": page, "pageSize": 30, "total": len(rankedRows),
		"evaluatedTotal": evaluated, "candidateCount": len(s.Rows), "filteredTotal": s.Filtered,
		"releaseId": dir.ID, "snapshotDate": dir.snapshotDate(s.Subjects), "indexVersion": "jl_" + dir.ID,
		"rankingVersion": dir.Version, "mode": s.Mode, "matchId": s.ID, "expiresAt": s.Expires,
	})
}

var handle = regexp.MustCompile("^[a-f0-9]{48}$")
var idemKey = regexp.MustCompile("^[A-Za-z0-9_-]{8,80}$")

func opaque() string { var b [24]byte; rand.Read(b[:]); return hex.EncodeToString(b[:]) }

func (h *V2) owner(c *gin.Context) string {
	if user, ok := middleware.GetAuthUser(c); ok {
		return fmt.Sprintf("jl:v2:%x:", sha256.Sum256([]byte(fmt.Sprint(user.PublicID, ":", user.TokenVersion, ":", user.JTI))))
	}
	id, _ := c.Cookie("jl_guest")
	if !handle.MatchString(id) {
		id = opaque()
	}
	c.SetSameSite(http.SameSiteStrictMode)
	c.SetCookie("jl_guest", id, 1800, "/api/v2", "", h.Production, true)
	return fmt.Sprintf("jl:v2:%x:", sha256.Sum256([]byte(id)))
}

func (h *V2) read(c *gin.Context, owner, id string, dir *directory, w r.Weights, page int) {
	start := time.Now()
	raw, err := h.Redis.Get(c.Request.Context(), owner+id).Bytes()
	middleware.TrackMatch(c).Cache = time.Since(start)
	if errors.Is(err, redis.Nil) {
		response.Error(c, 410, "expired", "match expired")
		return
	}
	var s session
	if err != nil || json.Unmarshal(raw, &s) != nil || s.ID != id {
		response.ServiceUnavailable(c, "session unavailable")
		return
	}
	s.respond(c, dir, w, page)
}

func (h *V2) Reorder(c *gin.Context) {
	var req reorder
	if !ValidateAllowedParams(c) || !middleware.DecodeStrictJSON(c, 16384, &req) {
		return
	}
	if len(req.Weights) == 0 || !handle.MatchString(req.ID) || req.Page < 0 || req.Page > 9999 {
		bad(c)
		return
	}
	startCatalog := time.Now()
	dir := h.catalog(c)
	stats := middleware.TrackMatch(c)
	stats.Catalog = time.Since(startCatalog)
	if dir == nil {
		return
	}
	h.read(c, h.owner(c), req.ID, dir, req.Weights, max(req.Page, 1))
}

const saveSession = `
local evicted=redis.call('LRANGE',KEYS[2],9,-1)
for _,key in ipairs(evicted) do redis.call('DEL',key) end
redis.call('LTRIM',KEYS[2],0,8)
redis.call('LPUSH',KEYS[2],KEYS[1])
redis.call('EXPIRE',KEYS[2],900)
redis.call('SET',KEYS[1],ARGV[1],'EX',900)
if #KEYS==3 then redis.call('SET',KEYS[3],ARGV[2],'EX',900) end
return 1`

func explanationFits(ctx context.Context) bool {
	deadline, ok := ctx.Deadline()
	return !ok || time.Until(deadline) > 2*time.Second
}

func (h *V2) Match(c *gin.Context) {
	ctx, cancel := context.WithTimeout(c.Request.Context(), 25*time.Second)
	defer cancel()
	c.Request = c.Request.WithContext(ctx)
	var req profile
	if !ValidateAllowedParams(c) || !middleware.DecodeStrictJSON(c, 16384, &req) {
		return
	}
	startCatalog := time.Now()
	dir := h.catalog(c)
	stats := middleware.TrackMatch(c)
	stats.Catalog = time.Since(startCatalog)
	if dir == nil {
		return
	}
	if req.Release != "" && req.Release != dir.ID {
		response.Conflict(c, "release changed")
		return
	}
	direction, ok := ValidateText(c, req.Direction, "direction", 200, true)
	if !ok {
		return
	}
	summary, ok := ValidateText(c, req.Summary, "summary", 4000, false)
	if !ok {
		return
	}
	text := strings.TrimSpace(direction + "\n" + summary)
	p := req.Preferences
	if req.Filters.Degree != "" && p.Degree != "" && (req.Filters.Degree != p.Degree || req.Filters.Year != p.Year) {
		response.BadRequest(c, response.CodeInvalidField, "inconsistent admission targets")
		return
	}
	subjects := req.Disciplines
	if !dir.checkSubjects(c, subjects) {
		return
	}
	if len(subjects) == 0 {
		subjects = dir.subjects
	}
	policy := dir.registry.ForSubjects(subjects)
	metrics := policy.Metrics()
	if len(p.Topics) > 0 && (!slices.Contains(metrics, "topic") || !distinct(p.Topics, func(t string) bool { return d.TopicNames[t] != "" })) {
		bad(c)
		return
	}
	if p.Math != nil && (!slices.Contains(metrics, "program") || !p.Math.Valid()) || slices.Contains(subjects, "math") && p.Degree != "" {
		bad(c)
		return
	}
	if p.Bio != nil && (!slices.Contains(metrics, "bioFacet") || !p.Bio.Valid()) {
		bad(c)
		return
	}
	if req.Weights == nil {
		req.Weights = r.Weights{}
		for i, v := range policy.Presets()["balanced"] {
			req.Weights[metrics[i]] = float64(v)
		}
	}
	w := req.Weights
	if !w.ValidFor(metrics) || !dir.validFilters(req.Filters, req.Disciplines) || !distinct(append(slices.Clone(p.First), p.Other...), func(k string) bool { return dir.schools[k] != "" }) || !validDegree(p.Degree, p.Year) {
		bad(c)
		return
	}
	w = dir.registry.ComparableWeights(subjects, maps.Clone(w))
	var disabled []string
	if slices.Contains(metrics, "topic") {
		// No comparable citation series before coverage calibration.
		disabled = append(disabled, "citations")
		w["citations"] = 0
		if len(p.Topics) == 0 {
			disabled = append(disabled, "topic")
			w["topic"] = 0
		}
	}
	if slices.Contains(metrics, "program") {
		if p.Math == nil || *p.Math == (r.MathPreferences{}) {
			disabled = append(disabled, "program")
			w["program"] = 0
		}
	} else if p.Degree == "" {
		disabled = append(disabled, "admission")
		w["admission"] = 0
	}
	if slices.Contains(metrics, "bioFacet") {
		if p.Bio == nil || p.Bio.Empty() {
			disabled = append(disabled, "bioFacet")
			w["bioFacet"] = 0
		}
	}
	if len(p.First)+len(p.Other) == 0 {
		disabled = append(disabled, "school")
		w["school"] = 0
	}
	if !w.ValidFor(metrics) {
		bad(c)
		return
	}
	terms := r.Terms(text)
	if len(terms) > 256 || (w["semantic"] > 0 && len(terms) == 0) {
		bad(c)
		return
	}
	owner := h.owner(c)
	s := session{Subjects: subjects, Disabled: disabled, ID: opaque(), Release: dir.ID, Mode: "structured"}
	keys := []string{owner + s.ID, owner + "sessions"}
	digest := ""
	if k := c.GetHeader("Idempotency-Key"); k != "" {
		if !idemKey.MatchString(k) {
			bad(c)
			return
		}
		raw, _ := json.Marshal(req)
		digest = fmt.Sprintf("%x:", sha256.Sum256(raw))
		key := owner + "idem:" + k
		fresh, err := h.Redis.SetNX(ctx, key, digest+"pending", 15*time.Minute).Result()
		if err != nil {
			response.ServiceUnavailable(c, "session unavailable")
			return
		}
		if !fresh {
			prior, err := h.Redis.Get(ctx, key).Result()
			id := strings.TrimPrefix(prior, digest)
			if err != nil || !handle.MatchString(id) {
				response.Conflict(c, "duplicate request, pending or failed")
				return
			}
			stats.Replay = true
			h.read(c, owner, id, dir, w, 1)
			return
		}
		keys = append(keys, key)
		defer func() {
			if c.Writer.Status() >= 400 {
				cleanup, stop := context.WithTimeout(context.WithoutCancel(ctx), time.Second)
				defer stop()
				h.Redis.Eval(cleanup, `if redis.call("GET",KEYS[1])==ARGV[1] then return redis.call("SET",KEYS[1],ARGV[2],"KEEPTTL") end return 0`, []string{key}, digest+"pending", digest+"failed")
			}
		}()
	}
	start := time.Now()
	entries := dir.selectEntries(req.Filters, nil, req.Disciplines)
	stats.Filter = time.Since(start)
	stats.Eligible = len(entries)
	s.Filtered = len(entries)
	if len(entries) > 20000 {
		response.BadRequest(c, "scope_too_large", "please narrow the filters")
		return
	}
	if w["semantic"] > 0 {
		s.Mode = "keywords"
	}
	var hits map[string]float64
	var done bool
	var confirm func()
	if len(entries) > 0 && w["semantic"] > 0 && h.AI != nil {
		// SetNX already probed the session store for callers with an idempotency key.
		if digest == "" && h.Redis.Ping(ctx).Err() != nil {
			response.ServiceUnavailable(c, "session unavailable")
			return
		}
		quota, charged, skip, aborted := h.Generation.acquireAIQuota(c, true)
		if aborted {
			return
		}
		defer func() {
			if !done {
				h.Generation.finishAIQuota(c, quota, charged, false)
			}
		}()
		confirm = func() { setQuotaHeaders(c, quota) }
		if !skip && charged {
			ids := make([]string, 0, len(entries))
			for _, e := range entries {
				if evidence(e) != "" {
					ids = append(ids, e.ID)
				}
			}
			stage, stop := context.WithTimeout(ctx, 12*time.Second)
			start = time.Now()
			snapshots := map[string]string{"cs": dir.WindowFor("cs").Date}
			for id, window := range dir.Sources {
				if window.SnapshotID != "" {
					snapshots[id] = window.SnapshotID
				}
			}
			observed, err := h.AI.RecallV2(stage, dir.ID, text, ids, snapshots, response.RequestID(c))
			stats.Recall = time.Since(start)
			stop()
			if err == nil && len(observed) > 0 && len(observed) <= 100 {
				valid := true
				for key, x := range observed {
					if !slices.Contains(ids, key) || math.IsNaN(x) || x < 0 || x > 1 {
						valid = false
						break
					}
				}
				if valid {
					hits = observed
					s.Mode = "semantic"
				}
			}

		}
	}
	start = time.Now()
	if len(p.Topics) > 0 {
		p95 := dir.engines[d.Micro].TopicP95(dir.Catalog, p.Topics)
		s.TopicP95 = &p95
		dir = s.scoringDirectory(dir)
	}
	query := r.NewKeywordQuery(text)
	for i, e := range entries {
		if i%128 == 0 && ctx.Err() != nil {
			response.ServiceUnavailable(c, "match deadline reached")
			return
		}
		research := float64(r.Unknown)
		switch s.Mode {
		case "semantic":
			var found bool
			research, found = hits[e.ID]
			if !found || evidence(e) == "" {
				continue
			}
		case "keywords":
			research = query.Score(e)
			if research <= 0 {
				continue
			}
		}
		s.Rows = append(s.Rows, candidate{ID: e.ID, Values: dir.engines[e.Discipline].Observe(e, p, research)})
	}
	// Apply preferences and person deduplication before limiting the local pool.
	if s.Mode != "semantic" {
		s.Evaluated = len(s.Rows)
		sorted := rank(s.Rows, dir, w, s.Mode)
		s.Rows = nil
		for _, v := range sorted[:min(100, len(sorted))] {
			s.Rows = append(s.Rows, v.candidate)
		}
	} else {
		s.Rows = s.Rows[:min(len(s.Rows), 100)]
		s.Evaluated = len(s.Rows)
	}
	if s.Mode == "semantic" && len(s.Rows) > 0 && explanationFits(ctx) {
		evidenceMap := map[string]string{}
		for _, v := range pageOf(rank(s.Rows, dir, w, s.Mode), 1, 5) {
			evidenceMap[v.ID] = evidence(dir.ByID[v.ID])
		}
		// Leave a full second for committing the private result.
		deadline, _ := ctx.Deadline()
		stats.Score = time.Since(start)
		start = time.Now()
		stage, stop := context.WithTimeout(ctx, min(9*time.Second, time.Until(deadline)-time.Second))
		reasons := h.AI.ExplainV2(stage, text, evidenceMap, response.RequestID(c))
		stop()
		stats.Explain = time.Since(start)
		for i, v := range s.Rows {
			if x := reasons[v.ID]; x != "" && evidenceMap[v.ID] != "" && len([]rune(x)) <= 160 && !strings.ContainsAny(x, "<>\r\n") {
				stats.Reasons++
				s.Rows[i].Reason = x
			}
		}
	} else {
		stats.Score = time.Since(start)
	}
	start = time.Now()
	s.Expires = time.Now().Add(15 * time.Minute).Unix()
	raw, err := json.Marshal(s)
	if err != nil || len(raw) > 65536 || h.Redis.Eval(ctx, saveSession, keys, raw, digest+s.ID).Err() != nil {
		response.ServiceUnavailable(c, "cannot save match")
		return
	}
	stats.Cache = time.Since(start)
	if h.Observe != nil {
		h.Observe(s.Mode)
	}
	done = s.Mode == "semantic" && len(s.Rows) > 0
	if done {
		stats.Charged = true
		confirm()
	}
	s.respond(c, dir, w, 1)
}
