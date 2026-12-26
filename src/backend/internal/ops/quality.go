package ops

import (
	"cmp"
	"errors"
	"math"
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
	Discipline        string `json:"discipline_id"`
	School            string `json:"school"`
	Day               string `json:"day"`
	Total             int    `json:"total"`
	Previous          *int   `json:"previous"`
	Profiles          int    `json:"profiles"`
	Titles            int    `json:"titles"`
	Research          int    `json:"research"`
	Papers            int    `json:"papers"`
	Portraits         int    `json:"portraits"`
	Citations         int    `json:"citations"`
	GovernedProfiles  int    `json:"governed_profiles"`
	GovernedTitles    int    `json:"governed_titles"`
	GovernedResearch  int    `json:"governed_research"`
	GovernedPortraits int    `json:"governed_portraits"`
}

func governedValue(e *d.Entry, field string, revMap map[string]d.Revision) string {
	raw := e.SourceValue(field)
	if revMap != nil {
		if r, ok := revMap[field]; ok {
			st := r.State(e)
			if (st == "active" || st == "conflict") && d.ValidEdit(field, r.ManualValue) {
				return r.ManualValue
			}
		}
	}
	return raw
}

func (m *coverage) observe(e *d.Entry, revMap map[string]d.Revision) {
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
	if e.SourceValue("portraitUrl") != "" {
		m.Portraits++
	}
	if len(e.Advisor.Papers) > 0 {
		m.Papers++
	}
	if (e.Advisor.Citations != nil && *e.Advisor.Citations >= 0) || len(e.Advisor.CitationSources) > 0 {
		m.Citations++
	}
	if governedValue(e, "officialProfile", revMap) != "" {
		m.GovernedProfiles++
	}
	if governedValue(e, "title", revMap) != "" {
		m.GovernedTitles++
	}
	if governedValue(e, "directions", revMap) != "" {
		m.GovernedResearch++
	}
	if governedValue(e, "portraitUrl", revMap) != "" {
		m.GovernedPortraits++
	}
}

type anomaly struct {
	Discipline string   `json:"discipline_id"`
	School     string   `json:"school"`
	Code       string   `json:"issue"`
	Severity   string   `json:"severity"`
	Dimension  string   `json:"dimension"`
	Count      int      `json:"affected"`
	Samples    []string `json:"samples,omitempty"`
}

type disciplineQuality struct {
	Discipline           string  `json:"discipline_id"`
	Day                  string  `json:"day"`
	Total                int     `json:"total"`
	Score                float64 `json:"score"`
	Grade                string  `json:"grade"`
	RawCompleteness      float64 `json:"raw_completeness"`
	GovernedCompleteness float64 `json:"governed_completeness"`
	Timeliness           float64 `json:"timeliness"`
	Uniqueness           float64 `json:"uniqueness"`
	Consistency          float64 `json:"consistency"`
	Continuity           float64 `json:"continuity"`
}

type overallQuality struct {
	ActiveDisciplines int     `json:"active_disciplines"`
	TotalAppointments int     `json:"total_appointments"`
	Score             float64 `json:"score"`
	Grade             string  `json:"grade"`
	CriticalAlerts    int     `json:"critical_alerts"`
	WarningAlerts     int     `json:"warning_alerts"`
	InfoAlerts        int     `json:"info_alerts"`
}

type qualityReport struct {
	Overall   overallQuality      `json:"overall"`
	Scores    []disciplineQuality `json:"scores"`
	Totals    []coverage          `json:"totals"`
	Schools   []coverage          `json:"schools"`
	Alerts    []anomaly           `json:"alerts"`
	Revisions map[string]int      `json:"revisions"`
}

func round1(x float64) float64 {
	return math.Round(max(0, min(100, x))*10) / 10
}

func qualityGrade(score float64, total int) string {
	if total == 0 {
		return "N/A"
	}
	switch {
	case score >= 90:
		return "A"
	case score >= 75:
		return "B"
	case score >= 60:
		return "C"
	default:
		return "D"
	}
}

func completenessScore(m coverage, hasActivity bool, governed bool) float64 {
	if m.Total == 0 {
		return 0
	}
	titles, profiles, research := m.Titles, m.Profiles, m.Research
	if governed {
		titles, profiles, research = m.GovernedTitles, m.GovernedProfiles, m.GovernedResearch
	}
	denom := float64(m.Total)
	if hasActivity {
		return round1(100 * (0.20*float64(titles) + 0.30*float64(profiles) + 0.30*float64(research) + 0.20*float64(m.Papers)) / denom)
	}
	return round1(100 * (0.25*float64(titles) + 0.35*float64(profiles) + 0.40*float64(research)) / denom)
}

type sampleSet struct {
	ids map[string]bool
}

func (s *sampleSet) add(id string) {
	if s.ids == nil {
		s.ids = map[string]bool{}
	}
	if id != "" {
		s.ids[id] = true
	}
}

func (s *sampleSet) count() int { return len(s.ids) }

func (s *sampleSet) top(limit int) []string {
	keys := make([]string, 0, len(s.ids))
	for k := range s.ids {
		keys = append(keys, k)
	}
	slices.Sort(keys)
	if len(keys) > limit {
		keys = keys[:limit]
	}
	return keys
}

func hasCitationDiscrepancy(e *d.Entry) bool {
	if e.Advisor.Citations != nil && *e.Advisor.Citations < 0 {
		return true
	}
	if len(e.Advisor.CitationSources) < 2 {
		return false
	}
	low, high := math.MaxInt, 0
	for _, src := range e.Advisor.CitationSources {
		if src.Total < 0 {
			return true
		}
		low = min(low, src.Total)
		high = max(high, src.Total)
	}
	return high >= 500 && high >= max(low, 1)*10
}

func hasOutlierPaperYear(e *d.Entry, currentYear int) bool {
	for _, p := range e.Advisor.Papers {
		if p.Year != 0 && (p.Year < 1950 || p.Year > currentYear+1) {
			return true
		}
	}
	return false
}

func assess(c *d.Catalog, edits []d.Revision, prior map[string]map[string]int, now time.Time) qualityReport {
	report := qualityReport{
		Scores:    []disciplineQuality{},
		Totals:    []coverage{},
		Schools:   []coverage{},
		Alerts:    []anomaly{},
		Revisions: map[string]int{},
	}

	byAppt := map[string]map[string]d.Revision{}
	conflictsBySchool := map[[2]string]*sampleSet{}
	orphansBySchool := map[[2]string]*sampleSet{}
	consistencyIssuesBySubj := map[string]int{}

	for _, r := range edits {
		var entry *d.Entry
		if c.ByID != nil {
			entry = c.ByID[r.AppointmentID]
		}
		state := r.State(entry)
		if state != "source" {
			report.Revisions[state]++
		}
		if byAppt[r.AppointmentID] == nil {
			byAppt[r.AppointmentID] = map[string]d.Revision{}
		}
		byAppt[r.AppointmentID][r.FieldName] = r

		subj, _, _ := strings.Cut(r.AppointmentID, "__")
		school := r.SchoolKey
		if entry != nil && entry.School != "" {
			school = entry.School
		}
		switch state {
		case "conflict":
			k := [2]string{subj, school}
			if conflictsBySchool[k] == nil {
				conflictsBySchool[k] = &sampleSet{}
			}
			conflictsBySchool[k].add(r.AppointmentID)
			consistencyIssuesBySubj[subj]++
		case "orphan":
			k := [2]string{subj, school}
			if orphansBySchool[k] == nil {
				orphansBySchool[k] = &sampleSet{}
			}
			orphansBySchool[k].add(r.AppointmentID)
			consistencyIssuesBySubj[subj]++
		}
	}

	for k, set := range conflictsBySchool {
		report.Alerts = append(report.Alerts, anomaly{
			Discipline: k[0], School: k[1], Code: "revision_conflict",
			Severity: "warning", Dimension: "consistency", Count: set.count(), Samples: set.top(3),
		})
	}
	for k, set := range orphansBySchool {
		report.Alerts = append(report.Alerts, anomaly{
			Discipline: k[0], School: k[1], Code: "revision_orphan",
			Severity: "warning", Dimension: "consistency", Count: set.count(), Samples: set.top(3),
		})
	}

	for _, subject := range d.IDs() {
		spec, _ := d.Lookup(subject)
		total := coverage{Discipline: subject}
		schools := map[string]*coverage{}

		// Uniqueness and consistency trackers within this discipline
		type ownerRecord struct {
			identity string
			firstID  string
			school   string
		}
		profiles := map[string]ownerRecord{}
		dupProfiles := map[string]*sampleSet{} // school -> sampleSet
		namesBySchool := map[[2]string]ownerRecord{}
		dupNames := map[string]*sampleSet{}
		yearOutliers := map[string]*sampleSet{}
		citationOutliers := map[string]*sampleSet{}
		dupTotalSet := &sampleSet{}

		for i := range c.Entries {
			e := &c.Entries[i]
			if e.Discipline != subject {
				continue
			}
			if total.Day == "" {
				total.Day = c.WindowFor(subject).Date
				if total.Day == "" {
					total.Day = c.Date
				}
			}
			revs := byAppt[e.ID]
			total.observe(e, revs)
			if schools[e.School] == nil {
				schools[e.School] = &coverage{Discipline: subject, School: e.School, Day: total.Day}
			}
			schools[e.School].observe(e, revs)

			identity := e.PersonID
			if identity == "" {
				identity = e.ID
			}
			profile := strings.TrimRight(e.SourceValue("officialProfile"), "/")
			if profile != "" {
				if other, ok := profiles[profile]; ok && other.identity != identity {
					if dupProfiles[e.School] == nil {
						dupProfiles[e.School] = &sampleSet{}
					}
					dupProfiles[e.School].add(other.firstID)
					dupProfiles[e.School].add(e.ID)
					dupTotalSet.add(other.firstID)
					dupTotalSet.add(e.ID)
				} else if !ok {
					profiles[profile] = ownerRecord{identity: identity, firstID: e.ID, school: e.School}
				}
			}

			normName := strings.ToLower(strings.Join(strings.Fields(e.Advisor.Name), " "))
			if normName != "" && e.School != "" {
				nk := [2]string{e.School, normName}
				if other, ok := namesBySchool[nk]; ok && other.identity != identity {
					if dupNames[e.School] == nil {
						dupNames[e.School] = &sampleSet{}
					}
					dupNames[e.School].add(other.firstID)
					dupNames[e.School].add(e.ID)
					dupTotalSet.add(other.firstID)
					dupTotalSet.add(e.ID)
				} else if !ok {
					namesBySchool[nk] = ownerRecord{identity: identity, firstID: e.ID, school: e.School}
				}
			}

			if hasOutlierPaperYear(e, now.Year()) {
				if yearOutliers[e.School] == nil {
					yearOutliers[e.School] = &sampleSet{}
				}
				yearOutliers[e.School].add(e.ID)
				consistencyIssuesBySubj[subject]++
			}
			if hasCitationDiscrepancy(e) {
				if citationOutliers[e.School] == nil {
					citationOutliers[e.School] = &sampleSet{}
				}
				citationOutliers[e.School].add(e.ID)
				consistencyIssuesBySubj[subject]++
			}
		}

		for school, set := range dupProfiles {
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: school, Code: "duplicate_profile",
				Severity: "warning", Dimension: "uniqueness", Count: set.count(), Samples: set.top(3),
			})
		}
		for school, set := range dupNames {
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: school, Code: "duplicate_name",
				Severity: "info", Dimension: "uniqueness", Count: set.count(), Samples: set.top(3),
			})
		}
		for school, set := range yearOutliers {
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: school, Code: "publication_year_outlier",
				Severity: "warning", Dimension: "consistency", Count: set.count(), Samples: set.top(3),
			})
		}
		for school, set := range citationOutliers {
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: school, Code: "citation_discrepancy",
				Severity: "info", Dimension: "consistency", Count: set.count(), Samples: set.top(3),
			})
		}

		if total.Total == 0 {
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: "", Code: "no_snapshot",
				Severity: "critical", Dimension: "timeliness", Count: 0,
			})
			report.Totals = append(report.Totals, total)
			report.Scores = append(report.Scores, disciplineQuality{
				Discipline: subject, Total: 0, Grade: "N/A",
			})
			continue
		}

		slaDays := 10
		if subject == "cs" {
			slaDays = 3
		}
		timeliness := 100.0
		day, err := time.ParseInLocation(time.DateOnly, total.Day, now.Location())
		if err != nil || day.After(now) {
			timeliness = 0
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: "", Code: "invalid_date",
				Severity: "critical", Dimension: "timeliness", Count: total.Total,
			})
		} else if now.After(day.AddDate(0, 0, slaDays)) {
			overdueDays := int(now.Sub(day.AddDate(0, 0, slaDays)).Hours()/24) + 1
			timeliness = round1(100 - float64(overdueDays)*5)
			sev := "warning"
			if overdueDays > slaDays {
				sev = "critical"
			}
			report.Alerts = append(report.Alerts, anomaly{
				Discipline: subject, School: "", Code: "stale",
				Severity: sev, Dimension: "timeliness", Count: total.Total,
			})
		}

		continuityPenalty := 0.0
		hasPrior := len(prior[subject]) > 0
		if hasPrior {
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
			if p := m.Previous; p != nil && *p > 0 {
				if m.Total == 0 {
					continuityPenalty += 25
					report.Alerts = append(report.Alerts, anomaly{
						Discipline: subject, School: key, Code: "roster_loss",
						Severity: "critical", Dimension: "continuity", Count: *p,
					})
				} else if *p >= 5 && m.Total*4 <= *p*3 {
					continuityPenalty += 12
					report.Alerts = append(report.Alerts, anomaly{
						Discipline: subject, School: key, Code: "roster_loss",
						Severity: "warning", Dimension: "continuity", Count: *p - m.Total,
					})
				} else if *p >= 10 && m.Total*2 >= *p*3 {
					continuityPenalty += 8
					report.Alerts = append(report.Alerts, anomaly{
						Discipline: subject, School: key, Code: "roster_surge",
						Severity: "warning", Dimension: "continuity", Count: m.Total - *p,
					})
				}
			}
			if m.Total >= 5 {
				if m.Research*2 < m.Total {
					report.Alerts = append(report.Alerts, anomaly{
						Discipline: subject, School: key, Code: "low_research",
						Severity: "warning", Dimension: "completeness", Count: m.Total - m.Research,
					})
				}
				if m.Profiles*2 < m.Total {
					report.Alerts = append(report.Alerts, anomaly{
						Discipline: subject, School: key, Code: "low_profiles",
						Severity: "warning", Dimension: "completeness", Count: m.Total - m.Profiles,
					})
				}
				if spec.HasActivity && m.Papers*10 < m.Total*3 {
					report.Alerts = append(report.Alerts, anomaly{
						Discipline: subject, School: key, Code: "low_papers",
						Severity: "warning", Dimension: "completeness", Count: m.Total - m.Papers,
					})
				}
			}
		}

		rawComp := completenessScore(total, spec.HasActivity, false)
		govComp := completenessScore(total, spec.HasActivity, true)
		uniqueness := round1(100 * (1 - float64(dupTotalSet.count())/float64(total.Total)))
		consistency := round1(100 - min(100, float64(consistencyIssuesBySubj[subject])*100/float64(max(total.Total, 1))*2))
		continuity := 85.0
		if hasPrior {
			continuity = round1(100 - continuityPenalty)
		}
		composite := round1(0.35*govComp + 0.20*timeliness + 0.15*uniqueness + 0.15*consistency + 0.15*continuity)
		report.Scores = append(report.Scores, disciplineQuality{
			Discipline:           subject,
			Day:                  total.Day,
			Total:                total.Total,
			Score:                composite,
			Grade:                qualityGrade(composite, total.Total),
			RawCompleteness:      rawComp,
			GovernedCompleteness: govComp,
			Timeliness:           timeliness,
			Uniqueness:           uniqueness,
			Consistency:          consistency,
			Continuity:           continuity,
		})
		report.Totals = append(report.Totals, total)
	}

	report.finalizeOverall()
	return report
}

func (report *qualityReport) finalizeOverall() {
	slices.SortFunc(report.Alerts, func(a, b anomaly) int {
		sevRank := func(s string) int {
			switch s {
			case "critical":
				return 0
			case "warning":
				return 1
			default:
				return 2
			}
		}
		return cmp.Or(
			cmp.Compare(sevRank(a.Severity), sevRank(b.Severity)),
			cmp.Compare(a.Discipline, b.Discipline),
			cmp.Compare(a.School, b.School),
			cmp.Compare(a.Code, b.Code),
		)
	})
	var weightedSum float64
	var active, appts, crit, warn, info int
	for _, s := range report.Scores {
		if s.Total > 0 {
			active++
			appts += s.Total
			weightedSum += s.Score * float64(s.Total)
		}
	}
	for _, a := range report.Alerts {
		switch a.Severity {
		case "critical":
			crit++
		case "warning":
			warn++
		default:
			info++
		}
	}
	overallScore := 0.0
	if appts > 0 {
		overallScore = round1(weightedSum / float64(appts))
	}
	report.Overall = overallQuality{
		ActiveDisciplines: active,
		TotalAppointments: appts,
		Score:             overallScore,
		Grade:             qualityGrade(overallScore, appts),
		CriticalAlerts:    crit,
		WarningAlerts:     warn,
		InfoAlerts:        info,
	}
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
			unavailable = append(unavailable, anomaly{
				Discipline: subject, School: "", Code: "history_unavailable",
				Severity: "warning", Dimension: "continuity", Count: 0,
			})
			continue
		}
		prior[subject] = map[string]int{}
		for _, v := range counts {
			prior[subject][v.SchoolKey] = v.Total
		}
	}
	zone := time.FixedZone("UTC+8", 8*3600)
	report := assess(c, edits, prior, time.Now().In(zone))
	if len(unavailable) > 0 {
		report.Alerts = append(report.Alerts, unavailable...)
		report.finalizeOverall()
	}
	return report, nil
}
