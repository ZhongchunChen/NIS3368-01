package discipline

import (
	"encoding/json"
	"fmt"
	"regexp"
	"strings"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/repository"
	"gorm.io/gorm"
)

var namedIntake = regexp.MustCompile(`(?i)^(Fall|Spring|Summer|Winter|Intake) ([0-9]{4})$`)

func (c *Catalog) loadCS(db *gorm.DB, fixtures bool) error {
	var snap model.FacultySnapshot
	q := db.Order("snapshot_date DESC").Limit(1)
	if !fixtures {
		q = q.Where("COALESCE(manifest->>'$.mock','false') <> 'true'")
	}
	r := q.Find(&snap)
	if r.Error != nil || r.RowsAffected == 0 {
		return r.Error
	}
	c.Date = snap.SnapshotDate.Format("2006-01-02")
	c.First, c.Last = int(snap.PublicationYearFrom), int(snap.PublicationYearTo)
	type row struct {
		model.Faculty
		School     string
		SchoolRank int
		Multi      bool
	}
	var rows []row
	q = db.Table("faculty f").Select("f.*,s.name_en AS school,s.us_news_rank AS school_rank,JSON_CONTAINS_PATH(s.coverage,'one','$.unified_author_work_rows') AS multi").
		Joins("JOIN schools s USING(snapshot_date,school_key)").Where("f.snapshot_date=?", c.Date)
	if !fixtures {
		q = q.Where("COALESCE(f.profile->>'$.mock','false') <> 'true'")
	}
	if err := q.Order("f.faculty_id").Scan(&rows).Error; err != nil {
		return err
	}
	repo := repository.NewFacultyRepository(db)
	for i := 0; i < len(rows); i += 256 {
		batch := rows[i:min(len(rows), i+256)]
		ids := make([]string, len(batch))
		for j, f := range batch {
			ids[j] = f.FacultyID
		}
		parts, err := repo.HydrateFaculty(db.Statement.Context, snap.SnapshotDate, ids)
		if err != nil {
			return err
		}
		for _, f := range batch {
			id := f.FacultyID
			ev, notes, pubs := parts.EvidenceByFaculty[id], parts.AdmissionsByFaculty[id], parts.PublicationsByFaculty[id]
			for j, n := range notes {
				if n.YearBasis != nil && *n.YearBasis != "" {
					continue
				}
				var meta struct {
					Method string
					Term   string `json:"term_label"`
				}
				if json.Unmarshal(n.Notice, &meta) == nil && meta.Method == "dated_first_party_statement" {
					if m := namedIntake.FindStringSubmatch(meta.Term); m != nil && m[2] == fmt.Sprint(n.NoticeYear) {
						basis := "entry"
						notes[j].YearBasis = &basis
					}
				}
			}
			dto := model.BuildAdvisorDTO(f.Faculty, f.School, ev, notes, pubs)
			var evidence []string
			for _, item := range ev {
				evidence = append(evidence, item.EvidenceText)
			}
			text := strings.Join(evidence, " ")
			e := Entry{ID: "cs__" + id, Discipline: "cs", School: f.SchoolKey, Rank: f.SchoolRank, Title: f.Title, Advisor: dto,
				Annual: map[int]int{}, Multi: f.Multi, Fields: model.ClassifyAcademicFields(text), Research: model.CleanText(text, 2400)}
			for _, p := range pubs {
				if p.Kind == "published" || (!f.Multi && p.Kind == "") {
					e.Annual[int(p.PublicationYear)]++
				}
			}
			c.Entries = append(c.Entries, e)
		}
	}
	return nil
}
