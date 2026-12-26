package discipline

import (
	"fmt"
	"slices"
	"strings"

	"gorm.io/gorm"
)

type RankingValue struct {
	Provider     string `json:"provider"`
	EditionYear  int    `json:"editionYear,omitempty"`
	RankMin      int    `json:"rankMin"`
	RankMax      int    `json:"rankMax"`
	Display      string `json:"display"`
	SubjectLabel string `json:"subjectLabel,omitempty"`
	ScopeNote    string `json:"scopeNote,omitempty"`
	Origin       string `json:"origin,omitempty"`
}

type RankingProviderInfo struct {
	ID          string   `json:"id"`
	Name        string   `json:"name"`
	ShortName   string   `json:"shortName"`
	Disciplines []string `json:"disciplines"`
	ScopeNote   string   `json:"scopeNote,omitempty"`
}

type providerMeta struct {
	ID        string
	Name      string
	ShortName string
	ScopeNote string
}

var rankingProviderOrder = []providerMeta{
	{ID: "usnews_grad", Name: "U.S. News 研究生院排名", ShortName: "USN", ScopeNote: "美国研究生项目同行评议榜（微电子口径为宽口径 EE）"},
	{ID: "csrankings", Name: "CSRankings 开源顶会榜", ShortName: "CSRankings", ScopeNote: "仅覆盖计算机科学顶会论文产出"},
	{ID: "gras", Name: "软科世界一流学科 (GRAS)", ShortName: "GRAS", ScopeNote: "Top 50 后为区间名次（微电子口径为 EE）"},
	{ID: "qs_subject", Name: "QS 学科排名", ShortName: "QS", ScopeNote: "50/100 名后为区间名次（微电子口径为 EE）"},
	{ID: "openalex", Name: "OpenAlex 开源科研产出榜", ShortName: "OpenAlex", ScopeNote: "基于 OpenAlex 近五年开源文献计量产出计算，非商业主观榜"},
}

func ValidRankingProvider(id string) bool {
	for _, m := range rankingProviderOrder {
		if m.ID == id {
			return true
		}
	}
	return false
}

func normalizeSchoolLookup(name string) string {
	s := strings.ToLower(strings.TrimSpace(name))
	replacer := strings.NewReplacer(",", " ", "-", " ", "–", " ", "—", " ", "/", " ", "(", " ", ")", " ")
	s = replacer.Replace(s)
	return strings.Join(strings.Fields(s), " ")
}

// EntryRanking returns the resolved ranking for a provider, falling back to legacy CS Rank for usnews_grad.
func (e *Entry) EntryRanking(provider string) (RankingValue, bool) {
	if provider == "" {
		provider = "usnews_grad"
	}
	if provider == "none" {
		return RankingValue{}, false
	}
	if e.Rankings != nil {
		if rv, ok := e.Rankings[provider]; ok && rv.RankMin > 0 {
			return rv, true
		}
	}
	if provider == "usnews_grad" && e.Discipline == "cs" && e.Rank > 0 {
		return RankingValue{
			Provider:     "usnews_grad",
			RankMin:      e.Rank,
			RankMax:      e.Rank,
			Display:      fmt.Sprint(e.Rank),
			SubjectLabel: "CS",
		}, true
	}
	return RankingValue{}, false
}

// PublicRankings returns a copy of all available rankings on an entry including legacy CS fallback.
func (e *Entry) PublicRankings() map[string]RankingValue {
	out := make(map[string]RankingValue, len(e.Rankings)+1)
	for k, v := range e.Rankings {
		if v.RankMin > 0 {
			out[k] = v
		}
	}
	if _, ok := out["usnews_grad"]; !ok && e.Discipline == "cs" && e.Rank > 0 {
		out["usnews_grad"] = RankingValue{
			Provider:     "usnews_grad",
			RankMin:      e.Rank,
			RankMax:      e.Rank,
			Display:      fmt.Sprint(e.Rank),
			SubjectLabel: "CS",
		}
	}
	if len(out) == 0 {
		return nil
	}
	return out
}

// AvailableRankingProviders summarizes providers present on loaded entries.
func (c *Catalog) AvailableRankingProviders() []RankingProviderInfo {
	byProvider := map[string]map[string]bool{}
	for i := range c.Entries {
		e := &c.Entries[i]
		for p := range e.PublicRankings() {
			if byProvider[p] == nil {
				byProvider[p] = map[string]bool{}
			}
			byProvider[p][e.Discipline] = true
		}
	}
	out := make([]RankingProviderInfo, 0, len(byProvider))
	for _, meta := range rankingProviderOrder {
		discSet := byProvider[meta.ID]
		if len(discSet) == 0 {
			continue
		}
		discs := make([]string, 0, len(discSet))
		for _, id := range []string{"cs", "math", Micro, Bio} {
			if discSet[id] {
				discs = append(discs, id)
			}
		}
		out = append(out, RankingProviderInfo{
			ID:          meta.ID,
			Name:        meta.Name,
			ShortName:   meta.ShortName,
			Disciplines: discs,
			ScopeNote:   meta.ScopeNote,
		})
	}
	return out
}

func (c *Catalog) HasRanking(disciplineID, provider string) bool {
	if provider == "none" {
		return false
	}
	if provider == "" {
		provider = "usnews_grad"
	}
	for i := range c.Entries {
		e := &c.Entries[i]
		if e.Discipline != disciplineID {
			continue
		}
		if _, ok := e.EntryRanking(provider); ok {
			return true
		}
	}
	return false
}

// loadRankings attaches published rows from independent ranking tables when present.
// Missing ranking tables are tolerated so deployments without the optional migration keep working.
func (c *Catalog) loadRankings(db *gorm.DB) {
	type releaseRow struct {
		ReleaseID    string
		Provider     string
		DisciplineID string
		EditionYear  int
		SubjectLabel string
		ScopeNote    string
	}
	var releases []releaseRow
	err := db.Raw(`SELECT release_id, provider, discipline_id, edition_year, subject_label, scope_note
 FROM ranking_releases WHERE status='published'
 ORDER BY edition_year DESC, published_at DESC, release_id DESC`).Scan(&releases).Error
	if err != nil {
		// Table may not be installed yet; keep legacy CS rankings intact.
		c.RankingProviders = c.AvailableRankingProviders()
		return
	}
	type pair struct{ provider, discipline string }
	active := map[pair]releaseRow{}
	releaseIDs := make([]string, 0, len(releases))
	for _, rel := range releases {
		k := pair{rel.Provider, rel.DisciplineID}
		if _, exists := active[k]; exists {
			continue
		}
		active[k] = rel
		releaseIDs = append(releaseIDs, rel.ReleaseID)
	}
	if len(releaseIDs) == 0 {
		c.RankingProviders = c.AvailableRankingProviders()
		return
	}

	type aliasRow struct {
		SourceSystem      string
		RawKey            string
		CanonicalSchoolID string
	}
	var aliases []aliasRow
	_ = db.Raw("SELECT source_system, raw_key, canonical_school_id FROM school_aliases").Scan(&aliases).Error
	aliasMap := map[string]map[string]string{}
	for _, a := range aliases {
		if aliasMap[a.SourceSystem] == nil {
			aliasMap[a.SourceSystem] = map[string]string{}
		}
		aliasMap[a.SourceSystem][strings.ToLower(strings.TrimSpace(a.RawKey))] = a.CanonicalSchoolID
		aliasMap[a.SourceSystem][normalizeSchoolLookup(a.RawKey)] = a.CanonicalSchoolID
	}

	type rankRow struct {
		ReleaseID         string
		CanonicalSchoolID string
		Provider          string
		DisciplineID      string
		EditionYear       int
		RankMin           int
		RankMax           int
		RankDisplay       string
		Origin            string
	}
	var rows []rankRow
	if err := db.Raw(`SELECT release_id, canonical_school_id, provider, discipline_id, edition_year,
 rank_min, rank_max, rank_display, origin
 FROM school_subject_rankings WHERE release_id IN ?`, releaseIDs).Scan(&rows).Error; err != nil {
		c.RankingProviders = c.AvailableRankingProviders()
		return
	}

	byKey := map[string]RankingValue{}
	for _, r := range rows {
		rel := active[pair{r.Provider, r.DisciplineID}]
		if rel.ReleaseID != r.ReleaseID {
			continue
		}
		key := r.Provider + "|" + r.DisciplineID + "|" + r.CanonicalSchoolID
		byKey[key] = RankingValue{
			Provider:     r.Provider,
			EditionYear:  r.EditionYear,
			RankMin:      r.RankMin,
			RankMax:      r.RankMax,
			Display:      r.RankDisplay,
			SubjectLabel: rel.SubjectLabel,
			ScopeNote:    rel.ScopeNote,
			Origin:       r.Origin,
		}
	}

	providers := make([]string, 0, len(active))
	for k := range active {
		if !slices.Contains(providers, k.provider) {
			providers = append(providers, k.provider)
		}
	}

	for i := range c.Entries {
		e := &c.Entries[i]
		schoolKeyLower := strings.ToLower(strings.TrimSpace(e.School))
		schoolNameNorm := normalizeSchoolLookup(e.Advisor.School)
		for _, p := range providers {
			cid := schoolKeyLower
			if m := aliasMap[e.Discipline]; m != nil {
				if mapped := m[schoolKeyLower]; mapped != "" {
					cid = mapped
				} else if mapped := m[schoolNameNorm]; mapped != "" {
					cid = mapped
				}
			}
			if _, ok := byKey[p+"|"+e.Discipline+"|"+cid]; !ok {
				if m := aliasMap[p]; m != nil {
					if mapped := m[schoolNameNorm]; mapped != "" {
						cid = mapped
					} else if mapped := m[schoolKeyLower]; mapped != "" {
						cid = mapped
					}
				}
			}
			if rv, ok := byKey[p+"|"+e.Discipline+"|"+cid]; ok {
				if e.Rankings == nil {
					e.Rankings = map[string]RankingValue{}
				}
				e.Rankings[p] = rv
				if p == "usnews_grad" && e.Discipline == "cs" && rv.RankMin > 0 {
					e.Rank = rv.RankMin
				}
			}
		}
	}
	c.RankingProviders = c.AvailableRankingProviders()
}
