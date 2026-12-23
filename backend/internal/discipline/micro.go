package discipline

import (
	"encoding/json"
	"fmt"
	"slices"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"gorm.io/gorm"
)

const Micro = "microelectronics"

var TopicNames = map[string]string{
	"analog": "模拟、混合信号与射频集成电路", "digital": "数字集成电路与芯片架构", "eda": "EDA 与芯片验证",
	"devices": "半导体器件与晶体管", "process": "微纳制造与先进封装", "memory": "存储器与存算一体",
	"power": "功率半导体与电源芯片", "photonics": "硅光与集成光电子", "mems": "MEMS 与微型传感器", "ic": "集成电路与微电子综合",
}

type MicroWork struct {
	Year int
	Tags []string
}
type MicroFeatures struct {
	Tier      string      `json:"tier"`
	Topics    []string    `json:"topics"`
	Sources   []string    `json:"sources"`
	Published []MicroWork `json:"published,omitempty"`
}

func (c *Catalog) loadMicro(db *gorm.DB) error {
	var w Window
	r := db.Raw("SELECT snapshot_id, CAST(observed_on AS CHAR) AS date, YEAR(observed_on) AS last FROM micro_snapshots ORDER BY observed_on DESC,batch_no DESC LIMIT 1").Scan(&w)
	if r.Error != nil || r.RowsAffected == 0 {
		return r.Error
	}
	w.First = w.Last - 4
	var people []struct{ FacultyID, SchoolKey, SchoolName, Name, Title, ProfileURL, Tier, Research string }
	if err := db.Raw(`SELECT faculty_id,school_key,school_name,name,title,profile_url,tier,research
 FROM micro_faculty JOIN micro_schools USING(snapshot_id,school_key)
 WHERE snapshot_id=? ORDER BY faculty_id`, w.SnapshotID).Scan(&people).Error; err != nil {
		return err
	}
	if len(people) == 0 {
		return fmt.Errorf("empty microelectronics snapshot")
	}
	if c.Version == "cs-v2.0" && len(c.Entries) > 0 {
		c.Sources["cs"] = c.WindowFor("cs")
	}
	c.Sources[Micro] = w
	c.Version = "multi-v2.2"
	entries := make([]Entry, len(people))
	byID := map[string]*Entry{}
	for i, p := range people {
		name := model.CleanText(p.Name, 160)
		profile := model.SanitizeHTTPSURL(&p.ProfileURL)
		text := model.CleanText(p.Research, 2400)
		a := model.AdvisorDTO{ID: p.FacultyID, Name: name, Initials: model.ComputeInitials(name), School: model.CleanText(p.SchoolName, 255),
			OfficialProfile: profile, HasProfile: profile != nil, Directions: model.CleanText(text, 400), Majors: []string{"微电子"}, Admissions: []model.AdvisorAdmissionDTO{}, Papers: []model.AdvisorPaperDTO{}}
		entries[i] = Entry{ID: Micro + "__" + p.FacultyID, Discipline: Micro, Title: model.CleanText(p.Title, 160), School: p.SchoolKey, Multi: true,
			Micro: &MicroFeatures{Tier: p.Tier, Sources: []string{}}, Advisor: a, Research: text, Annual: map[int]int{}}
		byID[p.FacultyID] = &entries[i]
	}
	var topics []struct{ FacultyID, TopicCode string }
	if err := db.Raw("SELECT faculty_id,topic_code FROM micro_faculty_topics WHERE snapshot_id=? ORDER BY faculty_id,topic_code", w.SnapshotID).Scan(&topics).Error; err != nil {
		return err
	}
	for _, t := range topics {
		e := byID[t.FacultyID]
		if e == nil || TopicNames[t.TopicCode] == "" {
			return fmt.Errorf("invalid microelectronics topic")
		}
		e.Fields = append(e.Fields, t.TopicCode)
		e.Micro.Topics = e.Fields
		if e.Advisor.AcademicField == "" {
			e.Advisor.AcademicField = TopicNames[t.TopicCode]
		}
	}
	var sources []struct{ FacultyID, Source string }
	if err := db.Raw(`SELECT faculty_id, evidence->>'$.source' AS source FROM micro_research_evidence
 WHERE snapshot_id=? AND JSON_LENGTH(evidence->'$.terms')>0 ORDER BY faculty_id,seq`, w.SnapshotID).Scan(&sources).Error; err != nil {
		return err
	}
	for _, v := range sources {
		m := byID[v.FacultyID].Micro
		if u := model.SanitizeHTTPSURL(&v.Source); u != nil && len(m.Sources) < 3 && !slices.Contains(m.Sources, *u) {
			m.Sources = append(m.Sources, *u)
		}
	}
	var admissions []struct {
		FacultyID string
		Notice    []byte
	}
	if err := db.Raw("SELECT faculty_id,notice FROM micro_admissions WHERE snapshot_id=? ORDER BY faculty_id,seq", w.SnapshotID).Scan(&admissions).Error; err != nil {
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
		a := &byID[v.FacultyID].Advisor
		if u := model.SanitizeHTTPSURL(&n.Source); u != nil {
			a.Admissions = append(a.Admissions, model.AdvisorAdmissionDTO{Year: n.Year, Degree: model.CleanText(n.Degree, 40), Status: model.CleanText(n.Status, 50), YearBasis: n.Basis, URL: u})
		}
	}
	var obs []struct {
		FacultyID, Provider, Observed, URL string
		Total                              int
	}
	if err := db.Raw("SELECT faculty_id,provider,total,CAST(observed_on AS CHAR) AS observed,url FROM micro_citation_observations WHERE snapshot_id=? ORDER BY faculty_id,provider", w.SnapshotID).Scan(&obs).Error; err != nil {
		return err
	}
	for _, v := range obs {
		a := &byID[v.FacultyID].Advisor
		a.CitationSources = append(a.CitationSources, model.CitationSourceDTO{Provider: v.Provider, Total: v.Total, ObservedAt: v.Observed, URL: model.SanitizeHTTPSURL(&v.URL)})
	}
	var papers []struct {
		FacultyID, WorkID, Kind, Title, URL string
		PublicationYear                     int
		Tags                                []byte
	}
	if err := db.Raw(`SELECT faculty_id,work_id,kind,title,url,publication_year,tags FROM micro_faculty_publications
 WHERE snapshot_id=? ORDER BY faculty_id,publication_year DESC,work_id`, w.SnapshotID).Scan(&papers).Error; err != nil {
		return err
	}
	for _, v := range papers {
		e := byID[v.FacultyID]
		a := &e.Advisor
		if v.Kind == "published" {
			var tags []string
			if err := json.Unmarshal(v.Tags, &tags); err != nil {
				return err
			}
			e.Micro.Published = append(e.Micro.Published, MicroWork{v.PublicationYear, tags})
			e.Annual[v.PublicationYear]++
			n := len(e.Micro.Published)
			a.Publications = &n
		}
		if len(a.Papers) < 5 && v.Kind != "other" {
			a.Papers = append(a.Papers, model.AdvisorPaperDTO{Kind: v.Kind, WorkID: v.WorkID, Title: model.CleanText(v.Title, 512), Year: v.PublicationYear, URL: model.SanitizeHTTPSURL(&v.URL)})
			a.Paper = a.Papers[0].Title
			a.PaperYear = &a.Papers[0].Year
		}
	}
	c.Entries = append(c.Entries, entries...)
	return nil
}
