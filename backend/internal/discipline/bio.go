package discipline

import (
	"encoding/json"
	"fmt"
	"slices"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"gorm.io/gorm"
)

const Bio = "bio"

var BioFacetKinds = []string{
	"subfields",
	"model_organisms",
	"biological_systems",
	"research_methods",
	"disease_focus",
}

var BioFacetValues = map[string][]string{
	"model_organisms": {
		"小鼠", "斑马鱼", "果蝇", "秀丽隐杆线虫", "拟南芥", "酵母", "大鼠", "非洲爪蟾",
	},
	"biological_systems": {
		"细胞", "干细胞", "基因", "基因组", "蛋白质", "RNA", "DNA", "酶",
		"神经系统", "免疫系统", "植物", "染色体", "心脏", "组织", "种群",
		"生态系统", "微生物群落",
	},
	"research_methods": {
		"结构生物学", "生物信息学", "计算生物学", "计算建模", "数学建模",
		"显微成像", "系统生物学", "野外研究", "统计分析",
	},
	"disease_focus": {
		"感染性疾病", "肿瘤", "神经退行性疾病", "糖尿病", "心血管疾病",
		"自身免疫疾病", "成瘾", "抑郁症", "遗传性疾病",
	},
	"subfields": {
		"生物化学、生物物理与结构生物学", "生物化学与分子生物学", "细胞生物学与生物物理学",
		"发育生物学与神经科学", "生态与环境科学", "进化生物学", "整合与个体生物学",
		"细胞生物学", "肿瘤生物学", "计算生物学", "遗传学", "人类疾病研究",
		"免疫学", "微生物学", "神经生物学", "干细胞与发育生物学", "植物生物学",
		"基因组学", "生物信息学", "发育生物学", "结构生物学", "生态学",
		"神经科学", "生物化学",
	},
}

func ValidBioFacet(kind, value string) bool {
	allowed, ok := BioFacetValues[kind]
	return ok && slices.Contains(allowed, value)
}

type BioFeatures struct {
	Department string              `json:"department"`
	RoleGroup  string              `json:"roleGroup"`
	LabURL     *string             `json:"labUrl,omitempty"`
	Facets     map[string][]string `json:"facets"`
	Sources    []string            `json:"sources"`
	PaperScope string              `json:"paperScope"`
}

func (c *Catalog) loadBio(db *gorm.DB) error {
	var w Window
	r := db.Raw("SELECT snapshot_id, CAST(observed_on AS CHAR) AS date, YEAR(observed_on) AS last FROM bio_snapshots ORDER BY observed_on DESC, batch_no DESC LIMIT 1").Scan(&w)
	if r.Error != nil || r.RowsAffected == 0 {
		return r.Error
	}
	w.First = w.Last - 4

	var people []struct {
		FacultyID, SchoolKey, SchoolName, Name, Title, RoleGroup, Department string
		ProfileURL, Research                                                 string
		LabURL, PortraitURL                                                  *string
	}
	if err := db.Raw(`SELECT f.faculty_id, f.school_key, s.school_name, f.name, f.title, f.role_group,
 f.department, f.profile_url, f.lab_url, f.portrait_url, f.research
 FROM bio_faculty AS f JOIN bio_schools AS s USING(snapshot_id, school_key)
 WHERE f.snapshot_id=? ORDER BY f.faculty_id`, w.SnapshotID).Scan(&people).Error; err != nil {
		return err
	}
	if len(people) == 0 {
		return fmt.Errorf("empty biology snapshot")
	}

	if c.Version == "cs-v2.0" && len(c.Entries) > 0 {
		c.Sources["cs"] = c.WindowFor("cs")
	}
	c.Sources[Bio] = w
	c.Version = "multi-v2.3"

	entries := make([]Entry, len(people))
	byID := make(map[string]*Entry, len(people))
	for i, p := range people {
		name := model.CleanText(p.Name, 160)
		profile := model.SanitizeHTTPSURL(&p.ProfileURL)
		lab := model.SanitizeHTTPSURL(p.LabURL)
		portrait := model.SanitizeHTTPSURL(p.PortraitURL)
		text := model.CleanText(p.Research, 2400)
		a := model.AdvisorDTO{
			ID:              p.FacultyID,
			Name:            name,
			Initials:        model.ComputeInitials(name),
			School:          model.CleanText(p.SchoolName, 255),
			OfficialProfile: profile,
			HasProfile:      profile != nil,
			PortraitURL:     portrait,
			Directions:      model.CleanText(text, 400),
			Majors:          []string{"生物学"},
			Admissions:      []model.AdvisorAdmissionDTO{},
			Papers:          []model.AdvisorPaperDTO{},
		}
		entries[i] = Entry{
			ID:         Bio + "__" + p.FacultyID,
			Discipline: Bio,
			Title:      model.CleanText(p.Title, 160),
			School:     p.SchoolKey,
			Multi:      true,
			Bio: &BioFeatures{
				Department: model.CleanText(p.Department, 160),
				RoleGroup:  model.CleanText(p.RoleGroup, 32),
				LabURL:     lab,
				Facets:     map[string][]string{},
				Sources:    []string{},
				PaperScope: "profile_selection",
			},
			Advisor:  a,
			Research: text,
			Annual:   map[int]int{},
		}
		byID[p.FacultyID] = &entries[i]
	}

	var facets []struct{ FacultyID, FacetKind, FacetValue string }
	if err := db.Raw("SELECT faculty_id, facet_kind, facet_value FROM bio_faculty_facets WHERE snapshot_id=? ORDER BY faculty_id, facet_kind, facet_value", w.SnapshotID).Scan(&facets).Error; err != nil {
		return err
	}
	for _, f := range facets {
		e := byID[f.FacultyID]
		if e == nil || !ValidBioFacet(f.FacetKind, f.FacetValue) {
			return fmt.Errorf("invalid biology facet %s=%q", f.FacetKind, f.FacetValue)
		}
		e.Bio.Facets[f.FacetKind] = append(e.Bio.Facets[f.FacetKind], f.FacetValue)
		if f.FacetKind == "subfields" {
			e.Fields = append(e.Fields, f.FacetValue)
			if e.Advisor.AcademicField == "" {
				e.Advisor.AcademicField = f.FacetValue
			}
		}
	}

	var sources []struct{ FacultyID, Source string }
	if err := db.Raw(`SELECT faculty_id, evidence->>'$.source' AS source FROM bio_research_evidence
 WHERE snapshot_id=? ORDER BY faculty_id, seq`, w.SnapshotID).Scan(&sources).Error; err != nil {
		return err
	}
	for _, v := range sources {
		e := byID[v.FacultyID]
		if e == nil {
			continue
		}
		if u := model.SanitizeHTTPSURL(&v.Source); u != nil && len(e.Bio.Sources) < 3 && !slices.Contains(e.Bio.Sources, *u) {
			e.Bio.Sources = append(e.Bio.Sources, *u)
		}
	}

	var admissions []struct {
		FacultyID string
		Notice    []byte
	}
	if err := db.Raw("SELECT faculty_id, notice FROM bio_admissions WHERE snapshot_id=? ORDER BY faculty_id, seq", w.SnapshotID).Scan(&admissions).Error; err != nil {
		return err
	}
	for _, v := range admissions {
		var n struct {
			Year                   int
			Degree, Status, Source string
			Basis                  string `json:"year_basis"`
		}
		if err := json.Unmarshal(v.Notice, &n); err != nil {
			return err
		}
		e := byID[v.FacultyID]
		if e == nil {
			continue
		}
		if u := model.SanitizeHTTPSURL(&n.Source); u != nil {
			e.Advisor.Admissions = append(e.Advisor.Admissions, model.AdvisorAdmissionDTO{
				Year:      n.Year,
				Degree:    model.CleanText(n.Degree, 40),
				Status:    model.CleanText(n.Status, 50),
				YearBasis: n.Basis,
				URL:       u,
			})
		}
	}

	var papers []struct {
		FacultyID, WorkID, Citation string
		Title, URL                  *string
		PublicationYear             *int
	}
	if err := db.Raw(`SELECT faculty_id, work_id, publication_year, title, url, citation
 FROM bio_faculty_publications WHERE snapshot_id=?
 ORDER BY faculty_id, (publication_year IS NULL), publication_year DESC, work_id`, w.SnapshotID).Scan(&papers).Error; err != nil {
		return err
	}
	for _, v := range papers {
		e := byID[v.FacultyID]
		if e == nil || len(e.Advisor.Papers) >= 5 {
			continue
		}
		title := ""
		if v.Title != nil && *v.Title != "" {
			title = model.CleanText(*v.Title, 512)
		} else {
			title = model.CleanText(v.Citation, 240)
		}
		year := 0
		if v.PublicationYear != nil {
			year = *v.PublicationYear
		}
		e.Advisor.Papers = append(e.Advisor.Papers, model.AdvisorPaperDTO{
			Kind:   "selection",
			WorkID: v.WorkID,
			Title:  title,
			Year:   year,
			URL:    model.SanitizeHTTPSURL(v.URL),
		})
		if e.Advisor.Paper == "" {
			e.Advisor.Paper = title
			if v.PublicationYear != nil {
				y := *v.PublicationYear
				e.Advisor.PaperYear = &y
			}
		}
	}

	c.Entries = append(c.Entries, entries...)
	return nil
}
