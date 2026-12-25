package discipline

import (
	"errors"
	"log/slog"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/go-sql-driver/mysql"
	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

// Revision deliberately excludes operator identity, evidence, and ticket data.
// Only the latest *decision* matters, including a release back to the source.
type Revision struct {
	AppointmentID string `json:"appointmentId"`
	FieldName     string `json:"field"`
	Revision      uint32 `json:"revision"`
	SchoolKey     string `json:"schoolKey"`
	BaseValue     string `json:"base"`
	ManualValue   string `json:"manual"`
	Decision      string `json:"decision"`
}

func LatestRevisions(db *gorm.DB) ([]Revision, error) {
	var items []Revision
	err := db.Raw(`SELECT r.appointment_id,r.field_name,r.revision,r.school_key,r.base_value,r.manual_value,r.decision
 FROM advisor_revisions r
 JOIN (SELECT appointment_id, field_name, MAX(revision) AS revision FROM advisor_revisions
       GROUP BY appointment_id,field_name) latest USING(appointment_id,field_name,revision)
 ORDER BY r.appointment_id,r.field_name`).Scan(&items).Error
	return items, err
}

func (c *Catalog) loadRevisions(tx *gorm.DB) error {
	items, err := LatestRevisions(tx)
	// Support a rolling upgrade from a database predating the ledger. A failed
	// read of an existing ledger must not silently discard corrections.
	var mysqlErr *mysql.MySQLError
	if errors.As(err, &mysqlErr) && mysqlErr.Number == 1146 {
		slog.Warn("advisor revision ledger missing; apply database/governance.sql")
		return nil
	}
	if err != nil {
		return err
	}
	c.ApplyRevisions(items)
	return nil
}

func EditableFields() []string {
	return []string{"name", "title", "officialProfile", "portraitUrl", "directions"}
}

func (e *Entry) SourceValue(field string) string {
	if e == nil {
		return ""
	}
	switch field {
	case "name":
		return e.Advisor.Name
	case "title":
		return e.Title
	case "officialProfile":
		if e.Advisor.OfficialProfile != nil {
			return *e.Advisor.OfficialProfile
		}
	case "portraitUrl":
		if e.Advisor.PortraitURL != nil {
			return *e.Advisor.PortraitURL
		}
	case "directions":
		if e.Advisor.Directions != model.FallbackDirections {
			return e.Advisor.Directions
		}
	}
	return ""
}

func ValidEdit(field, value string) bool {
	if !utf8.ValidString(value) || strings.IndexFunc(value, unicode.IsControl) >= 0 || strings.TrimSpace(value) != value {
		return false
	}
	switch field {
	case "name", "title":
		return value != "" && utf8.RuneCountInString(value) <= 160
	case "directions":
		return value != "" && value != model.FallbackDirections && utf8.RuneCountInString(value) <= 400
	case "officialProfile", "portraitUrl":
		return value == "" || model.SanitizeHTTPSURL(&value) != nil
	}
	return false
}

// Compare each field separately. An unrelated change to the appointment
// does not force a review. Absence or a changed school never creates a person.
func (r Revision) State(e *Entry) string {
	switch {
	case r.Revision == 0 || r.Decision == "release":
		return "source"
	case e == nil || e.School != r.SchoolKey || e.ID != r.AppointmentID:
		return "orphan"
	case e.SourceValue(r.FieldName) == r.ManualValue:
		return "aligned"
	case e.SourceValue(r.FieldName) != r.BaseValue:
		return "conflict"
	default:
		return "active"
	}
}

// Called exactly once on an unpublished catalog, never on shared cached entries.
func (c *Catalog) ApplyRevisions(revisions []Revision) {
	for _, r := range revisions {
		e := c.ByID[r.AppointmentID]
		state := r.State(e)
		if (state != "active" && state != "conflict") || !ValidEdit(r.FieldName, r.ManualValue) {
			continue
		}
		switch r.FieldName {
		case "name":
			e.Advisor.Name = r.ManualValue
			e.Advisor.Initials = model.ComputeInitials(r.ManualValue)
		case "title":
			e.Title = r.ManualValue
		case "officialProfile":
			e.Advisor.OfficialProfile = model.SanitizeHTTPSURL(&r.ManualValue)
			e.Advisor.HasProfile = e.Advisor.OfficialProfile != nil
		case "portraitUrl":
			e.Advisor.PortraitURL = model.SanitizeHTTPSURL(&r.ManualValue)
		case "directions":
			e.Advisor.Directions = r.ManualValue
			e.Research = r.ManualValue
			if e.Discipline == "cs" {
				e.Fields = model.ClassifyAcademicFields(e.Research)
				e.Advisor.AcademicField = model.FallbackAcademicField
				if len(e.Fields) > 0 {
					e.Advisor.AcademicField = e.Fields[0]
				}
			}
		}
		e.CorrectedFields = append(e.CorrectedFields, r.FieldName)
	}
}
