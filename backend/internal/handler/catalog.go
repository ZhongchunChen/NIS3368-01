package handler

import (
	"cmp"
	"context"
	"errors"
	"maps"
	"net/http"
	"net/netip"
	"slices"
	"strconv"
	"strings"
	"sync"

	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/service"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
)

type ReleaseSource interface {
	Load(context.Context) (*d.Catalog, error)
}

type Retrieval interface {
	RecallV2(context.Context, string, string, []string, map[string]string, string) (map[string]float64, error)
	ExplainV2(context.Context, string, map[string]string, string) map[string]string
}

type V2 struct {
	Observe         func(string)
	DisableMatching bool
	Registry        r.Registry
	Source          ReleaseSource
	Redis           *redis.Client
	AI              Retrieval
	Generation      *GenerationHandler
	Production      bool
	mu              sync.Mutex
	current         *directory
}

type directory struct {
	*d.Catalog
	bySchool map[string][]*d.Entry
	schools  map[string]string
	fields   []string
	engines  r.Engines
	registry r.Registry
	subjects []string
}

func (h *V2) catalog(c *gin.Context) *directory {
	cat, err := h.Source.Load(c.Request.Context())
	if err != nil {
		if errors.Is(err, gorm.ErrRecordNotFound) {
			response.Error(c, http.StatusServiceUnavailable, response.CodeNoSnapshot, "暂无可用的导师数据。")
		} else {
			response.ServiceUnavailable(c, "导师数据加载失败，请稍后重试。")
		}
		return nil
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.current != nil && h.current.ID == cat.ID && maps.Equal(h.current.Unavailable, cat.Unavailable) {
		return h.current
	}
	registry := h.Registry
	if registry == nil {
		registry = r.Registered()
	}
	engines, err := registry.Build(cat)
	if err != nil {
		response.ServiceUnavailable(c, "unsupported snapshot")
		return nil
	}
	dir := &directory{Catalog: cat, bySchool: make(map[string][]*d.Entry), schools: map[string]string{}, fields: []string{}, engines: engines, registry: registry}
	for id := range engines {
		dir.subjects = append(dir.subjects, id)
	}
	slices.Sort(dir.subjects)
	for i := range cat.Entries {
		e := &cat.Entries[i]
		dir.bySchool[e.School] = append(dir.bySchool[e.School], e)
		dir.schools[e.School] = e.Advisor.School
		for _, f := range e.Fields {
			if !slices.Contains(dir.fields, f) {
				dir.fields = append(dir.fields, f)
			}
		}
	}
	slices.Sort(dir.fields)
	h.current = dir
	return dir
}

func (h *V2) Disciplines(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	dir := h.catalog(c)
	if dir == nil {
		return
	}
	items := []gin.H{}
	for _, id := range dir.subjects {
		schools := map[string]string{}
		fields := []string{}
		for i := range dir.Entries {
			e := &dir.Entries[i]
			if e.Discipline != id {
				continue
			}
			schools[e.School] = e.Advisor.School
			for _, f := range e.Fields {
				if !slices.Contains(fields, f) {
					fields = append(fields, f)
				}
			}
		}
		slices.Sort(fields)
		def := dir.registry[id]
		window := dir.WindowFor(id)
		var labels map[string]string
		if id == d.Micro {
			labels = d.TopicNames
		}
		var bioFacets map[string][]string
		if id == d.Bio {
			bioFacets = map[string][]string{}
			for i := range dir.Entries {
				e := &dir.Entries[i]
				if e.Discipline != d.Bio || e.Bio == nil {
					continue
				}
				for kind, vals := range e.Bio.Facets {
					for _, v := range vals {
						if !slices.Contains(bioFacets[kind], v) {
							bioFacets[kind] = append(bioFacets[kind], v)
						}
					}
				}
			}
			for kind := range bioFacets {
				slices.Sort(bioFacets[kind])
			}
		}
		discProviders := []string{}
		for _, p := range dir.AvailableRankingProviders() {
			if slices.Contains(p.Disciplines, id) {
				discProviders = append(discProviders, p.ID)
			}
		}
		spec, _ := d.Lookup(id)
		items = append(items, gin.H{"topicNames": labels, "bioFacets": bioFacets, "hasSchoolRank": len(discProviders) > 0, "rankingProviders": discProviders, "hasComparableCitations": spec.HasCitations, "hasPublicationActivity": spec.HasActivity, "id": id, "name": def.Name, "schools": schools, "fields": fields, "metrics": def.Policy.Metrics(), "common": def.Comparable, "presets": def.Policy.Presets(), "snapshotDate": window.Date, "firstYear": window.First, "lastYear": window.Last})
	}
	response.OK(c, gin.H{"matchingEnabled": !h.DisableMatching, "releaseId": dir.ID, "snapshotDate": dir.Date, "firstYear": dir.First, "lastYear": dir.Last, "rankingVersion": dir.Version, "rankingProviders": dir.AvailableRankingProviders(), "items": items})
}

func (h *V2) Usage(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	gen := h.Generation
	if _, ok := middleware.GetAuthUser(c); !ok {
		h.owner(c)
	} // Establish the guest session before the first billable request.
	ip := c.ClientIP()
	mask := "unknown"
	if a, err := netip.ParseAddr(ip); err == nil {
		a = a.Unmap()
		bits := 48
		if a.Is4() {
			bits = 24
		}
		mask = netip.PrefixFrom(a, bits).Masked().String()
	}
	key, tier, scope := "anon:"+ip, model.AIQuotaTierBasic, "ip"
	ctx := c.Request.Context()
	if u, ok := middleware.GetAuthUser(c); ok {
		profile, err := gen.tierLookup.GetProfile(ctx, u.PublicID)
		if err != nil {
			response.ServiceUnavailable(c, "usage unavailable")
			return
		}
		key, tier, scope = u.PublicID, profile.AIQuotaTier, "account"
	}
	q, err := gen.quota.Status(ctx, key, tier)
	if err != nil {
		response.ServiceUnavailable(c, "usage unavailable")
		return
	}
	response.OK(c, gin.H{"ipMasked": mask, "quotaScope": scope, "limit": q.Limit, "remaining": q.Remaining, "resetAt": q.ResetAt, "aiEnabled": h.AI != nil})
}

type filters struct {
	Schools []string          `json:"schoolKeys"`
	Fields  []string          `json:"fieldCodes"`
	Bio     *r.BioPreferences `json:"bio,omitempty"`
	Query   string            `json:"query"`
	Degree  string            `json:"degree"`
	Year    int               `json:"entryYear"`
}

func distinct(values []string, valid func(string) bool) bool {
	if len(values) > 50 {
		return false
	}
	seen := map[string]bool{}
	for _, v := range values {
		if seen[v] || !valid(v) {
			return false
		}
		seen[v] = true
	}
	return true
}

// Explicit selections must resolve in full. An unfiltered request can still
// use the other available subjects during a first import or a read failure.
func (dir *directory) checkSubjects(c *gin.Context, ids []string) bool {
	if !distinct(ids, func(id string) bool { return dir.engines[id] != nil || dir.Unavailable[id] != 0 }) {
		bad(c)
		return false
	}
	var issue d.SnapshotIssue
	for _, id := range ids {
		issue = max(issue, dir.Unavailable[id])
	}
	switch issue {
	case d.UnreadableSnapshot:
		response.ServiceUnavailable(c, "所选学科的导师数据加载失败，请稍后重试。")
	case d.MissingSnapshot:
		response.Error(c, http.StatusServiceUnavailable, response.CodeNoSnapshot, "所选学科暂无可用的导师数据。")
	default:
		return true
	}
	return false
}

func (dir *directory) validFilters(f filters, disc []string) bool {
	active := disc
	if len(active) == 0 {
		active = dir.subjects
	}
	if f.Degree != "" && slices.Contains(active, "math") {
		return false
	}
	if f.Bio != nil && !f.Bio.Empty() && (!slices.Contains(active, d.Bio) || !f.Bio.Valid()) {
		return false
	}
	return validDegree(f.Degree, f.Year) && distinct(f.Schools, func(k string) bool { return dir.schools[k] != "" }) && distinct(f.Fields, func(k string) bool { return slices.Contains(dir.fields, k) }) && len([]rune(f.Query)) <= 200
}

func (dir *directory) selectEntries(f filters, ids, subjects []string) []*d.Entry {
	out := make([]*d.Entry, 0)
	terms := r.Terms(f.Query)
	query := r.NewKeywordQuery(f.Query)
	var subset []*d.Entry
	n := len(dir.Entries)
	if len(ids) > 0 {
		for _, id := range ids {
			if e := dir.ByID[id]; e != nil {
				subset = append(subset, e)
			}
		}
		n = len(subset)
	} else if len(f.Schools) == 1 && dir.bySchool != nil {
		subset = dir.bySchool[f.Schools[0]]
		n = len(subset)
	}
	for i := range n {
		var e *d.Entry
		if subset != nil {
			e = subset[i]
		} else {
			e = &dir.Entries[i]
		}
		if len(subjects) > 0 && !slices.Contains(subjects, e.Discipline) {
			continue
		}
		if f.Degree != "" && (r.Preferences{Degree: f.Degree, Year: f.Year}).Admission(e) != 1 {
			continue
		}
		if len(f.Schools) > 0 && !slices.Contains(f.Schools, e.School) {
			continue
		}
		if len(f.Fields) > 0 && !slices.ContainsFunc(e.Fields, func(s string) bool { return slices.Contains(f.Fields, s) }) {
			continue
		}
		if f.Bio != nil && !f.Bio.Empty() && !bioMatchesFilter(e, f.Bio) {
			continue
		}
		if len(terms) > 0 && !query.MatchesName(e.Advisor.Name) && !query.MatchesName(e.Advisor.School) && query.Score(e) <= 0 {
			continue
		}
		out = append(out, e)
	}
	return out
}

func (dir *directory) snapshotDate(subjects []string) string {
	if len(subjects) == 1 {
		return dir.WindowFor(subjects[0]).Date
	}
	return dir.Date
}

func (dir *directory) public(e *d.Entry, recent bool) gin.H {
	return dir.publicWithRanking(e, recent, "usnews_grad")
}

func (dir *directory) publicWithRanking(e *d.Entry, recent bool, rankingProvider string) gin.H {
	w := dir.WindowFor(e.Discipline)
	from, to := w.First, w.Last
	if recent {
		from = max(from, to-1)
	}
	a := e.Advisor
	if a.Publications != nil {
		n := 0
		for y, count := range e.Annual {
			if y >= from && y <= to {
				n += count
			}
		}
		a.Publications = &n
	}
	row := gin.H{"appointmentId": e.ID, "disciplineId": e.Discipline, "schoolKey": e.School, "advisor": a, "multiSource": e.Multi, "campus": e.Campus, "snapshotDate": w.Date}
	if len(e.CorrectedFields) > 0 {
		row["correctedFields"] = e.CorrectedFields
	}
	if e.Title != "" {
		row["officialTitle"] = e.Title
	}
	if rankingProvider != "none" {
		if rv, ok := e.EntryRanking(rankingProvider); ok {
			row["schoolRank"] = rv.RankMin
			row["schoolRankDisplay"] = rv.Display
			if rv.SubjectLabel != "" {
				row["schoolRankLabel"] = rv.SubjectLabel
			}
		}
		if all := e.PublicRankings(); len(all) > 0 {
			row["rankings"] = all
		}
	}
	if e.Micro != nil {
		meta := *e.Micro
		meta.Published = nil
		row["microelectronics"] = meta
	}
	if e.Math != nil {
		meta := *e.Math
		meta.AnnualCredit = nil
		row["math"] = meta
	}
	if e.Bio != nil {
		row["bio"] = *e.Bio
	}
	return row
}

func bioMatchesFilter(e *d.Entry, want *r.BioPreferences) bool {
	if e.Bio == nil {
		return false
	}
	checks := []struct {
		kind   string
		values []string
	}{
		{"subfields", want.Subfields},
		{"model_organisms", want.ModelOrganisms},
		{"biological_systems", want.BiologicalSystems},
		{"research_methods", want.ResearchMethods},
		{"disease_focus", want.DiseaseFocus},
	}
	for _, chk := range checks {
		if len(chk.values) == 0 {
			continue
		}
		have := e.Bio.Facets[chk.kind]
		if !slices.ContainsFunc(have, func(v string) bool { return slices.Contains(chk.values, v) }) {
			return false
		}
	}
	return true
}

func pageOf[T any](items []T, page, size int) []T {
	start := min(len(items), (page-1)*size)
	return items[start:min(len(items), start+size)]
}

func bad(c *gin.Context) {
	response.BadRequest(c, response.CodeInvalidParam, "invalid filters, preferences or weights")
}

func (h *V2) Advisors(c *gin.Context) {
	if !ValidateAllowedParams(c, "discipline", "school", "field", "organism", "system", "method", "disease", "q", "period", "sort", "order", "page", "page_size", "id", "degree", "entryYear", "ranking") {
		return
	}
	dir := h.catalog(c)
	if dir == nil {
		return
	}
	if id := c.Param("appointmentId"); id != "" {
		e := dir.ByID[id]
		if e == nil {
			response.NotFound(c, response.CodeNotFound, "not found")
			return
		}
		row := dir.public(e, false)
		row["releaseId"] = dir.ID
		response.OK(c, row)
		return
	}
	q := c.Request.URL.Query()
	f := filters{Schools: q["school"], Fields: q["field"], Query: q.Get("q"), Degree: q.Get("degree")}
	if len(q["organism"])+len(q["system"])+len(q["method"])+len(q["disease"]) > 0 {
		f.Bio = &r.BioPreferences{
			ModelOrganisms:    q["organism"],
			BiologicalSystems: q["system"],
			ResearchMethods:   q["method"],
			DiseaseFocus:      q["disease"],
		}
	}
	if text := q.Get("entryYear"); text != "" {
		year, err := strconv.Atoi(text)
		if err != nil {
			bad(c)
			return
		}
		f.Year = year
	}
	for _, key := range []string{"q", "period", "sort", "order", "degree", "entryYear", "ranking"} {
		if _, ok := SingleParam(c, key); !ok {
			return
		}
	}
	rankingProvider := q.Get("ranking")
	if rankingProvider == "" {
		rankingProvider = "usnews_grad"
	} else if rankingProvider != "none" && !d.ValidRankingProvider(rankingProvider) {
		bad(c)
		return
	}
	if !dir.checkSubjects(c, q["discipline"]) {
		return
	}
	if !dir.validFilters(f, q["discipline"]) || !distinct(q["id"], func(k string) bool {
		prefix, id, ok := strings.Cut(k, "__")
		return ok && dir.engines[prefix] != nil && IsValidSlug(id)
	}) {
		bad(c)
		return
	}
	page, ok := ParsePage(c, 1)
	if !ok {
		return
	}
	size, ok := ParsePageSize(c, 30, 50)
	if !ok {
		return
	}
	recent := false
	switch q.Get("period") {
	case "", "all":
	case "recent":
		recent = true
	default:
		bad(c)
		return
	}
	key := q.Get("sort")
	order := q.Get("order")
	if !slices.Contains([]string{"", "name", "rank", "publications", "citations"}, key) || !slices.Contains([]string{"", "asc", "desc"}, order) {
		bad(c)
		return
	}
	subjects := q["discipline"]
	if len(subjects) == 0 {
		subjects = dir.subjects
	}
	if len(subjects) == 1 {
		disc := subjects[0]
		if key == "rank" && !dir.HasRanking(disc, rankingProvider) {
			bad(c)
			return
		}
		if disc != "cs" {
			if key == "citations" || (disc == d.Bio && key == "publications") {
				bad(c)
				return
			}
			if key == "" {
				key = "name"
			}
		} else if key == "" && !dir.HasRanking(disc, rankingProvider) {
			key = "name"
		}
	}
	if len(subjects) > 1 {
		if key != "" && key != "name" {
			bad(c)
			return
		}
		key = "name"
	}
	rows := dir.selectEntries(f, q["id"], q["discipline"])
	value := func(e *d.Entry) *int {
		switch key {
		case "citations":
			return e.Advisor.Citations
		case "publications":
			if e.Advisor.Publications == nil {
				return nil
			}
			n := 0
			w := dir.WindowFor(e.Discipline)
			from := w.First
			if recent {
				from = max(from, w.Last-1)
			}
			for year, count := range e.Annual {
				if year >= from && year <= w.Last {
					n += count
				}
			}
			return &n
		}
		if rv, ok := e.EntryRanking(rankingProvider); ok {
			v := rv.RankMin
			return &v
		}
		return nil
	}
	slices.SortFunc(rows, func(a, b *d.Entry) int {
		if key == "name" {
			diff := cmp.Compare(a.Advisor.Name, b.Advisor.Name)
			if order == "desc" {
				diff = -diff
			}
			return cmp.Or(diff, cmp.Compare(a.ID, b.ID))
		}
		x, y := value(a), value(b)
		if x == nil && y != nil {
			return 1
		}
		if x != nil && y == nil {
			return -1
		}
		diff := 0
		if x != nil {
			diff = cmp.Compare(*x, *y)
		}
		if key == "" || key == "rank" {
			if diff == 0 {
				ra, oka := a.EntryRanking(rankingProvider)
				rb, okb := b.EntryRanking(rankingProvider)
				if oka && okb {
					diff = cmp.Compare(ra.RankMax, rb.RankMax)
				}
			}
		}
		if order == "desc" {
			diff = -diff
		}
		return cmp.Or(diff, cmp.Compare(a.ID, b.ID))
	})
	items := []gin.H{}
	for _, e := range pageOf(rows, page, size) {
		items = append(items, dir.publicWithRanking(e, recent, rankingProvider))
	}
	response.OK(c, gin.H{"items": items, "total": len(rows), "page": page, "pageSize": size, "releaseId": dir.ID, "snapshotDate": dir.snapshotDate(subjects)})
}

// Template is the source-independent, unmetered drafting path.
func (h *V2) Template(c *gin.Context) {
	var req struct {
		ID         string `json:"appointmentId"`
		Release    string `json:"releaseId"`
		Experience string `json:"experience"`
		Variant    int    `json:"variant"`
		UseAI      bool   `json:"useAI"`
	}
	if !ValidateAllowedParams(c) || !middleware.DecodeStrictJSON(c, 16384, &req) {
		return
	}
	text, ok := ValidateText(c, req.Experience, "experience", 4000, false)
	if !ok {
		return
	}
	if req.Variant < 1 || req.Variant > 2 {
		bad(c)
		return
	}
	dir := h.catalog(c)
	if dir == nil {
		return
	}
	if req.Release != dir.ID {
		response.Conflict(c, "release changed")
		return
	}
	e := dir.ByID[req.ID]
	if e == nil {
		response.NotFound(c, response.CodeNotFound, "unknown appointment")
		return
	}
	// Existing v2 template callers continue to get a local, free draft unless
	// they explicitly request generation for a supported discipline.
	if req.UseAI {
		if e.Discipline != "cs" {
			bad(c)
			return
		}
		if h.Generation == nil || h.Generation.drafts == nil {
			response.ServiceUnavailable(c, "draft service unavailable")
			return
		}
		h.Generation.generateDraft(c, service.DraftInput{AdvisorID: e.Advisor.ID, SnapshotDate: dir.WindowFor(e.Discipline).Date,
			Published: &e.Advisor, OfficialTitle: e.Title, Release: dir.ID, Experience: text, Variant: req.Variant}, e.ID)
		return
	}
	dto := e.Advisor
	dto.ID = e.ID
	response.OK(c, service.ProgramTemplate(dto, e.Title, dir.WindowFor(e.Discipline).Date, text, req.Variant, e.Math != nil && e.Math.Degree == "ms"))
}

func validDegree(degree string, year int) bool {
	if degree == "" {
		return year == 0
	}
	return slices.Contains([]string{"phd", "ms", "summer"}, degree) && year >= 1900 && year <= 2200
}
