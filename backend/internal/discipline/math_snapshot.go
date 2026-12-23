package discipline

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"sort"
	"strings"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"gorm.io/gorm"
)

type mathPaper struct {
	WorkKey, Title, OpenalexID   string
	PublicationYear, AuthorCount int
	Affiliations, PilotMatches   []byte
}

func (c *Catalog) loadMath(db *gorm.DB) error {
	var snapshot struct {
		Window
		Quality []byte
	}
	r := db.Raw(`SELECT snapshot_id,CAST(observed_on AS CHAR) AS date, publication_year_from AS first,
 publication_year_to AS last,quality FROM math_snapshots WHERE method_version='journal-fractional-v1'
 ORDER BY captured_at DESC,snapshot_id DESC LIMIT 1`).Scan(&snapshot)
	if r.Error != nil || r.RowsAffected == 0 {
		return r.Error
	}
	sid := snapshot.SnapshotID
	var quality struct {
		Schools map[string]struct {
			Pages []struct {
				Year     int
				Complete bool
			} `json:"work_pages"`
		}
	}
	if err := json.Unmarshal(snapshot.Quality, &quality); err != nil {
		return err
	}
	var appointments []struct {
		ProgramKey, ProgramName, PersonKey, Name, SchoolKey, SchoolName, Title, Track, Delivery, Degree string
		RosterRole, AdvisorEligibility, CurrentRecruitment, ProfileURL, SourceURL, AdmissionsURL        string
		ResearchInterests                                                                               []byte
	}
	if err := db.Raw(`SELECT a.*,p.school_name,p.school_key,p.program_name,p.track,p.delivery,p.degree,
 p.admissions_url,n.name FROM math_appointments a JOIN math_programs p USING(snapshot_id,program_key)
 JOIN math_people n USING(snapshot_id,person_key) WHERE a.snapshot_id=? ORDER BY a.program_key,a.person_key`, sid).Scan(&appointments).Error; err != nil {
		return err
	}
	if len(appointments) == 0 {
		return nil
	}
	var papers []mathPaper
	if err := db.Raw(`SELECT w.work_key,w.title,w.openalex_id,w.publication_year,w.author_count,a.affiliations,a.pilot_matches
 FROM math_authorships a JOIN math_works w USING(snapshot_id,work_key)
 WHERE a.snapshot_id=? AND JSON_LENGTH(a.pilot_matches)>0 AND a.openalex_author_id IS NOT NULL
 ORDER BY w.publication_year DESC,w.work_key`, sid).Scan(&papers).Error; err != nil {
		return err
	}
	type credit struct {
		paper mathPaper
		share float64
	}
	byOwner := map[[2]string][]credit{}
	for _, p := range papers {
		var matches map[string]string
		var affiliations []string
		if json.Unmarshal(p.PilotMatches, &matches) != nil || json.Unmarshal(p.Affiliations, &affiliations) != nil || p.AuthorCount < 1 {
			return fmt.Errorf("invalid math authorship")
		}
		unique := map[string]bool{}
		for _, id := range affiliations {
			unique[id] = true
		}
		if len(unique) == 0 {
			return fmt.Errorf("missing affiliation")
		}
		for school, person := range matches {
			owner := [2]string{school, person}
			byOwner[owner] = append(byOwner[owner], credit{p, 1 / float64(p.AuthorCount*len(unique))})
		}
	}
	var labels []struct{ WorkKey, Taxonomy, TopicCode, TopicName string }
	if err := db.Raw("SELECT work_key,taxonomy,topic_code,topic_name FROM math_work_topics WHERE snapshot_id=? AND primary_topic", sid).Scan(&labels).Error; err != nil {
		return err
	}
	topics := map[string][]string{}
	for _, l := range labels {
		label := l.TopicName
		if strings.HasPrefix(l.Taxonomy, "MSC") {
			label = l.TopicCode
		}
		if label != "" {
			topics[l.WorkKey] = append(topics[l.WorkKey], l.Taxonomy+" "+model.CleanText(label, 100))
		}
	}
	if len(c.Entries) > 0 {
		c.Sources["cs"] = Window{Date: c.Date, First: c.First, Last: c.Last}
	}
	c.Sources["math"] = snapshot.Window
	c.Version = "multi-v2.1"
	for _, a := range appointments {
		// Preserve the original Python appointment ID (JSON array with comma-space).
		program, _ := json.Marshal(a.ProgramKey)
		id := fmt.Sprintf("%x", sha256.Sum256([]byte(fmt.Sprintf(`[%s, "%s"]`, program, a.PersonKey))))
		m := &MathFeatures{ProgramKey: a.ProgramKey, ProgramName: a.ProgramName, Track: a.Track, Degree: map[string]string{"PhD": "phd", "PhD/ScD": "phd", "MS": "ms"}[a.Degree],
			Delivery: a.Delivery, Role: a.RosterRole, Eligibility: a.AdvisorEligibility, Recruitment: a.CurrentRecruitment,
			Scope: "openalex_query_complete", AnnualCredit: map[int]float64{}}
		if u := model.SanitizeHTTPSURL(&a.SourceURL); u != nil {
			m.SourceURL = *u
		}
		if u := model.SanitizeHTTPSURL(&a.AdmissionsURL); u != nil {
			m.AdmissionsURL = *u
		}
		complete := map[int]bool{}
		for _, page := range quality.Schools[a.SchoolKey].Pages {
			complete[page.Year] = page.Complete
		}
		for y := snapshot.First; y <= snapshot.Last; y++ {
			if !complete[y] {
				m.Scope = "openalex_sample"
				break
			}
		}
		profile := model.SanitizeHTTPSURL(&a.ProfileURL)
		e := Entry{ID: "math__" + id, Discipline: "math", PersonID: "math:" + a.PersonKey, Title: a.Title, School: a.SchoolKey, Math: m, Fields: []string{}, Annual: map[int]int{}}
		dto := model.AdvisorDTO{ID: id, Name: a.Name, Initials: model.ComputeInitials(a.Name), School: a.SchoolName, Majors: []string{"数学"}, Region: "美国",
			OfficialProfile: profile, HasProfile: profile != nil, AcademicField: a.ProgramName, Papers: []model.AdvisorPaperDTO{}, Admissions: []model.AdvisorAdmissionDTO{}}
		fields := map[string]bool{}
		if a.RosterRole == "core" {
			seen := map[string]bool{}
			for _, v := range byOwner[[2]string{a.SchoolKey, a.PersonKey}] {
				p := v.paper
				if seen[p.WorkKey] {
					return fmt.Errorf("duplicate math attribution")
				}
				seen[p.WorkKey] = true
				e.Annual[p.PublicationYear]++
				m.AnnualCredit[p.PublicationYear] += v.share
				for _, label := range topics[p.WorkKey] {
					fields[label] = true
				}
				if len(dto.Papers) < 5 {
					url := "https://openalex.org/" + p.OpenalexID
					dto.Papers = append(dto.Papers, model.AdvisorPaperDTO{Kind: "published", WorkID: p.WorkKey, Title: model.CleanText(p.Title, 512), Year: p.PublicationYear, URL: model.SanitizeHTTPSURL(&url)})
				}
			}
			if n := len(seen); n > 0 {
				dto.Publications = &n
				dto.Paper = dto.Papers[0].Title
				dto.PaperYear = &dto.Papers[0].Year
			}
		}
		for f := range fields {
			e.Fields = append(e.Fields, f)
		}
		sort.Strings(e.Fields)
		var interests []struct{ Label string }
		if err := json.Unmarshal(a.ResearchInterests, &interests); err != nil {
			return err
		}
		var text []string
		for _, v := range interests {
			if label := model.CleanText(v.Label, 512); label != "" {
				text = append(text, label)
			}
		}
		if len(text) > 0 {
			dto.AcademicField = text[0]
		}
		e.Research = model.CleanText(strings.Join(append(text, e.Fields...), " · "), 2400)
		dto.Directions = model.CleanText(e.Research, 400)
		if dto.Directions == "" {
			dto.Directions = model.FallbackDirections
		}
		e.Advisor = dto
		c.Entries = append(c.Entries, e)
	}
	return nil
}
