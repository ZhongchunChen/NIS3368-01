package ops

import (
	"cmp"
	"errors"
	"net/http"
	"slices"
	"strings"
	"time"

	"gorm.io/gorm"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

// Compare appointments with appointments, never with distinct people. In
// particular, the same mathematics faculty member can teach several programs.
var previousSchools = map[string]string{
	"cs": `SELECT school_key,COUNT(*) total FROM faculty
 WHERE snapshot_date=(SELECT snapshot_date FROM faculty_snapshots WHERE COALESCE(manifest->>'$.mock','false')<>'true' ORDER BY snapshot_date DESC LIMIT 1 OFFSET 1)
 AND COALESCE(profile->>'$.mock','false')<>'true' GROUP BY school_key`,
	"math": `SELECT p.school_key,COUNT(*) total FROM math_appointments a JOIN math_programs p USING(snapshot_id,program_key)
 WHERE a.snapshot_id=(SELECT snapshot_id FROM math_snapshots WHERE method_version='journal-fractional-v1' ORDER BY captured_at DESC,snapshot_id DESC LIMIT 1 OFFSET 1) GROUP BY p.school_key`,
	d.Micro: `SELECT school_key,COUNT(*) total FROM micro_faculty WHERE snapshot_id=(SELECT snapshot_id FROM micro_snapshots ORDER BY observed_on DESC,batch_no DESC LIMIT 1 OFFSET 1) GROUP BY school_key`,
	d.Bio:   `SELECT school_key,COUNT(*) total FROM bio_faculty WHERE snapshot_id=(SELECT snapshot_id FROM bio_snapshots ORDER BY observed_on DESC,batch_no DESC LIMIT 1 OFFSET 1) GROUP BY school_key`,
}

type coverage struct {
	Discipline string `json:"discipline_id"`
	School     string `json:"school"`
	Day        string `json:"day"`
	Total      int    `json:"total"`
	Previous   *int   `json:"previous"`
	Profiles   int    `json:"profiles"`
	Titles     int    `json:"titles"`
	Research   int    `json:"research"`
	Papers     int    `json:"papers"`
}

func (m *coverage) observe(e *d.Entry) {
	m.Total++
	if e.SourceValue("officialProfile") != "" {
		m.Profiles++
	}
	if e.Title != "" {
		m.Titles++
	}
	if e.SourceValue("directions") != "" {
		m.Research++
	}
	if len(e.Advisor.Papers) > 0 {
		m.Papers++
	}
}

type anomaly struct {
	Discipline string `json:"discipline_id"`
	School     string `json:"school"`
	Code       string `json:"issue"`
	Count      int    `json:"affected"`
}
type qualityReport struct {
	Totals    []coverage     `json:"totals"`
	Schools   []coverage     `json:"schools"`
	Alerts    []anomaly      `json:"alerts"`
	Revisions map[string]int `json:"revisions"`
}

func assess(c *d.Catalog, edits []d.Revision, prior map[string]map[string]int, now time.Time) qualityReport {
	report := qualityReport{[]coverage{}, []coverage{}, []anomaly{}, map[string]int{}}
	for _, r := range edits {
		state := r.State(c.ByID[r.AppointmentID])
		if state != "source" {
			report.Revisions[state]++
		}
	}
	for _, subject := range d.IDs() {
		total := coverage{Discipline: subject}
		schools := map[string]*coverage{}
		profiles := map[string]string{}
		for i := range c.Entries {
			e := &c.Entries[i]
			if e.Discipline != subject {
				continue
			}
			total.Day = c.WindowFor(subject).Date
			total.observe(e)
			if schools[e.School] == nil {
				schools[e.School] = &coverage{Discipline: subject, School: e.School, Day: total.Day}
			}
			schools[e.School].observe(e)
			profile := strings.TrimRight(e.SourceValue("officialProfile"), "/")
			if profile != "" {
				identity := e.PersonID
				if identity == "" {
					identity = e.ID
				}
				if other, ok := profiles[profile]; ok && other != identity {
					report.Alerts = append(report.Alerts, anomaly{subject, e.School, "duplicate_profile", 1})
				}
				profiles[profile] = identity
			}
		}
		if total.Total == 0 {
			report.Alerts = append(report.Alerts, anomaly{subject, "", "no_snapshot", 0})
			report.Totals = append(report.Totals, total)
			continue
		}
		age := 10
		if subject == "cs" {
			age = 3
		}
		day, err := time.ParseInLocation(time.DateOnly, total.Day, now.Location())
		if err != nil || day.After(now) {
			report.Alerts = append(report.Alerts, anomaly{subject, "", "invalid_date", total.Total})
		} else if now.After(day.AddDate(0, 0, age)) {
			report.Alerts = append(report.Alerts, anomaly{subject, "", "stale", total.Total})
		}
		if len(prior[subject]) > 0 {
			n := 0
			for key, prev := range prior[subject] {
				n += prev
				if schools[key] == nil {
					schools[key] = &coverage{Discipline: subject, School: key, Day: total.Day}
				}
				schools[key].Previous = &prev
			}
			total.Previous = &n
		}
		keys := make([]string, 0, len(schools))
		for key := range schools {
			keys = append(keys, key)
		}
		slices.Sort(keys)
		for _, key := range keys {
			m := schools[key]
			report.Schools = append(report.Schools, *m)
			if p := m.Previous; p != nil && *p > 0 && (m.Total == 0 || (*p >= 5 && m.Total*4 <= *p*3)) {
				report.Alerts = append(report.Alerts, anomaly{subject, key, "roster_loss", *p - m.Total})
			}
			if m.Total >= 5 {
				if m.Research*2 < m.Total {
					report.Alerts = append(report.Alerts, anomaly{subject, key, "low_research", m.Total - m.Research})
				}
				if m.Profiles*2 < m.Total {
					report.Alerts = append(report.Alerts, anomaly{subject, key, "low_profiles", m.Total - m.Profiles})
				}
			}
		}
		report.Totals = append(report.Totals, total)
	}
	slices.SortFunc(report.Alerts, func(a, b anomaly) int {
		return cmp.Or(cmp.Compare(a.Discipline, b.Discipline), cmp.Compare(a.School, b.School), cmp.Compare(a.Code, b.Code))
	})
	return report
}

func (s *Server) quality(db *gorm.DB, r *http.Request) (any, error) {
	c, err := s.Catalog.Load(r.Context())
	if err != nil && !errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, err
	}
	if c == nil {
		c = &d.Catalog{}
	}
	edits, err := d.LatestRevisions(db)
	if err != nil {
		return nil, err
	}
	prior := map[string]map[string]int{}
	unavailable := []anomaly{}
	for _, subject := range d.IDs() {
		var counts []struct {
			SchoolKey string
			Total     int
		}
		if err := db.Raw(previousSchools[subject]).Scan(&counts).Error; err != nil {
			unavailable = append(unavailable, anomaly{subject, "", "history_unavailable", 0})
			continue
		}
		prior[subject] = map[string]int{}
		for _, v := range counts {
			prior[subject][v.SchoolKey] = v.Total
		}
	}
	zone := time.FixedZone("UTC+8", 8*3600)
	report := assess(c, edits, prior, time.Now().In(zone))
	report.Alerts = append(report.Alerts, unavailable...)
	return report, nil
}
