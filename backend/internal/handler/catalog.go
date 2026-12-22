package handler

import (
	"cmp"
	"context"
	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/middleware"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
	"github.com/ZhongchunChen/NIS3368-01/backend/pkg/response"
	"github.com/gin-gonic/gin"
	"github.com/redis/go-redis/v9"
	"net/netip"
	"slices"
	"strings"
	"sync"
)

type ReleaseSource interface {
	Load(context.Context) (*d.Catalog, error)
}
type Retrieval interface {
	RecallV2(context.Context, string, string, []string) (map[string]float64, error)
	ExplainV2(context.Context, string, map[string]string) map[string]string
}
type V2 struct {
	Source     ReleaseSource
	Redis      *redis.Client
	AI         Retrieval
	Generation *GenerationHandler
	Production bool
	mu         sync.Mutex
	current    *directory
}
type directory struct {
	*d.Catalog
	schools map[string]string
	fields  []string
	scoring *r.Engine
}

func (h *V2) catalog(c *gin.Context) *directory {
	cat, err := h.Source.Load(c.Request.Context())
	if err != nil {
		response.ServiceUnavailable(c, "no verified release")
		return nil
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.current != nil && h.current.ID == cat.ID {
		return h.current
	}
	dir := &directory{Catalog: cat, schools: map[string]string{}, fields: []string{}, scoring: r.New(cat, "cs", r.Policy{Formula: "cs.activity.v1", Activity: r.CSActivity})}
	for _, e := range cat.Entries {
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
	response.OK(c, gin.H{"releaseId": dir.ID, "snapshotDate": dir.Date, "firstYear": dir.First, "lastYear": dir.Last, "rankingVersion": dir.Version,
		"items": []gin.H{{"id": "cs", "name": "计算机科学", "schools": dir.schools, "fields": dir.fields, "metrics": r.Names, "presets": gin.H{"balanced": []int{55, 15, 10, 10, 10}, "research": []int{80, 5, 5, 5, 5}, "activity": []int{35, 10, 35, 15, 5}}}}})
}
func (h *V2) Usage(c *gin.Context) {
	if !ValidateAllowedParams(c) {
		return
	}
	gen := h.Generation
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
	Schools []string `json:"schoolKeys"`
	Fields  []string `json:"fieldCodes"`
	Query   string   `json:"query"`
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
func (dir *directory) valid(f filters, disc []string) bool {
	return distinct(disc, func(id string) bool { return id == "cs" }) && distinct(f.Schools, func(k string) bool { return dir.schools[k] != "" }) && distinct(f.Fields, func(k string) bool { return slices.Contains(dir.fields, k) }) && len([]rune(f.Query)) <= 200
}
func (dir *directory) selectEntries(f filters, ids []string) []*d.Entry {
	out := make([]*d.Entry, 0)
	terms := r.Terms(f.Query)
	for i := range dir.Entries {
		e := &dir.Entries[i]
		if len(ids) > 0 && !slices.Contains(ids, e.ID) {
			continue
		}
		if len(f.Schools) > 0 && !slices.Contains(f.Schools, e.School) {
			continue
		}
		if len(f.Fields) > 0 && !slices.ContainsFunc(e.Fields, func(s string) bool { return slices.Contains(f.Fields, s) }) {
			continue
		}
		if len(terms) > 0 {
			text := strings.ToLower(e.Advisor.Name + " " + e.Advisor.School + " " + e.Research)
			if !slices.ContainsFunc(terms, func(t string) bool { return strings.Contains(text, t) }) && r.Keywords(e, terms) <= 0 {
				continue
			}
		}
		out = append(out, e)
	}
	return out
}
func public(e *d.Entry, from, to int) gin.H {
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
	return gin.H{"appointmentId": e.ID, "disciplineId": e.Discipline, "schoolKey": e.School, "schoolRank": e.Rank, "advisor": a, "multiSource": e.Multi}
}
func pageOf[T any](items []T, page, size int) []T {
	start := min(len(items), (page-1)*size)
	return items[start:min(len(items), start+size)]
}
func bad(c *gin.Context) {
	response.BadRequest(c, response.CodeInvalidParam, "invalid filters, preferences or weights")
}
func (h *V2) Advisors(c *gin.Context) {
	if !ValidateAllowedParams(c, "discipline", "school", "field", "q", "period", "sort", "order", "page", "page_size", "id") {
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
		row := public(e, dir.First, dir.Last)
		row["releaseId"] = dir.ID
		response.OK(c, row)
		return
	}
	q := c.Request.URL.Query()
	f := filters{q["school"], q["field"], q.Get("q")}
	for _, key := range []string{"q", "period", "sort", "order"} {
		if _, ok := SingleParam(c, key); !ok {
			return
		}
	}
	if !dir.valid(f, q["discipline"]) || !distinct(q["id"], func(k string) bool { return strings.HasPrefix(k, "cs__") && IsValidSlug(k[4:]) }) {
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
	from := dir.First
	switch q.Get("period") {
	case "", "all":
	case "recent":
		from = max(from, dir.Last-1)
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
	rows := dir.selectEntries(f, q["id"])
	value := func(e *d.Entry) *int {
		switch key {
		case "citations":
			return e.Advisor.Citations
		case "publications":
			if e.Advisor.Publications == nil {
				return nil
			}
			n := 0
			for year, count := range e.Annual {
				if year >= from && year <= dir.Last {
					n += count
				}
			}
			return &n
		}
		return &e.Rank
	}
	slices.SortFunc(rows, func(a, b *d.Entry) int {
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
		if key == "name" {
			diff = cmp.Compare(a.Advisor.Name, b.Advisor.Name)
		}
		if order == "desc" {
			diff = -diff
		}
		return cmp.Or(diff, cmp.Compare(a.ID, b.ID))
	})
	items := []gin.H{}
	for _, e := range pageOf(rows, page, size) {
		items = append(items, public(e, from, dir.Last))
	}
	response.OK(c, gin.H{"items": items, "total": len(rows), "page": page, "pageSize": size, "releaseId": dir.ID, "snapshotDate": dir.Date})
}
