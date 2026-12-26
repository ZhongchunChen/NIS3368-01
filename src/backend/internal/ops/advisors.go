package ops

import (
	"cmp"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

var staleReview = errors.New("source or revision changed")

type reviewField struct {
	Field    string `json:"field"`
	Source   string `json:"source"`
	State    string `json:"state"`
	Revision uint32 `json:"revision"`
	Base     string `json:"base"`
	Manual   string `json:"manual"`
}

func reviewFields(e *discipline.Entry, edits map[string]discipline.Revision) []reviewField {
	fields := []reviewField{}
	for _, key := range discipline.EditableFields() {
		item := edits[key]
		fields = append(fields, reviewField{key, e.SourceValue(key), item.State(e), item.Revision, item.BaseValue, item.ManualValue})
	}
	return fields
}

type reviewItem struct {
	ID         string   `json:"appointment_id"`
	Name       string   `json:"name"`
	School     string   `json:"school"`
	SchoolKey  string   `json:"school_key"`
	Discipline string   `json:"discipline_id"`
	Status     string   `json:"status"`
	Missing    []string `json:"missing"`
	Corrected  []string `json:"corrected"`
}

func reviewItemFor(id string, e *discipline.Entry, edits map[string]discipline.Revision) reviewItem {
	subject, _, _ := strings.Cut(id, "__")
	item := reviewItem{ID: id, Discipline: subject, Status: "source", Missing: []string{}, Corrected: []string{}}
	if e != nil {
		item.Name, item.School, item.SchoolKey = e.Advisor.Name, e.Advisor.School, e.School
		for _, field := range discipline.EditableFields() {
			if e.SourceValue(field) == "" {
				item.Missing = append(item.Missing, field)
			}
		}
	}
	for _, field := range discipline.EditableFields() {
		edit, ok := edits[field]
		if !ok {
			continue
		}
		if item.SchoolKey == "" && edit.SchoolKey != "" {
			item.SchoolKey = edit.SchoolKey
		}
		if item.School == "" && edit.SchoolKey != "" {
			item.School = edit.SchoolKey
		}
		st := edit.State(e)
		if st == "active" || st == "conflict" {
			item.Corrected = append(item.Corrected, field)
		}
		switch st {
		case "orphan":
			item.Status = "orphan"
		case "conflict":
			if item.Status != "orphan" {
				item.Status = "conflict"
			}
		case "active":
			if item.Status != "orphan" && item.Status != "conflict" {
				item.Status = "active"
			}
		case "aligned":
			if item.Status == "source" {
				item.Status = "aligned"
			}
		}
	}
	return item
}

func sourceVersion(c *discipline.Catalog, subject string) string {
	w := c.WindowFor(subject)
	if w.SnapshotID != "" {
		return w.SnapshotID
	}
	return w.Date
}

func (s *Server) readAdvisors(db *gorm.DB, r *http.Request, offset int) (any, error) {
	catalog, err := s.Catalog.Load(r.Context())
	if err != nil && !errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, err
	}
	if catalog == nil {
		catalog = &discipline.Catalog{}
	}
	revisions, err := discipline.LatestRevisions(db)
	if err != nil {
		return nil, err
	}
	edits := make(map[string]map[string]discipline.Revision)
	for _, rev := range revisions {
		if edits[rev.AppointmentID] == nil {
			edits[rev.AppointmentID] = map[string]discipline.Revision{}
		}
		edits[rev.AppointmentID][rev.FieldName] = rev
	}
	p := r.URL.Query()
	if id := p.Get("id"); id != "" {
		e := catalog.ByID[id]
		if e == nil && edits[id] == nil {
			return nil, denied
		}
		item := reviewItemFor(id, e, edits[id])
		history, err := rows(db, `SELECT field_name,revision,source_version,base_value,manual_value,decision,evidence_url,ticket_id,actor,reason,created_at
   FROM advisor_revisions WHERE appointment_id=? ORDER BY created_at DESC,field_name,revision DESC LIMIT 50 OFFSET ?`, id, offset)
		if err != nil {
			return nil, err
		}
		return data{"item": item, "version": sourceVersion(catalog, item.Discipline), "fields": reviewFields(e, edits[id]), "history": history}, nil
	}
	query := strings.ToLower(strings.TrimSpace(p.Get("q")))
	schoolFilter := strings.ToLower(strings.TrimSpace(p.Get("school")))
	missingField := strings.TrimSpace(p.Get("missing"))
	if len(query) > 255 || len(schoolFilter) > 128 {
		return nil, denied
	}
	if missingField != "" && !slices.Contains(discipline.EditableFields(), missingField) {
		return nil, denied
	}
	subject, state := p.Get("discipline"), p.Get("state")
	schoolNames := map[string]string{}
	for i := range catalog.Entries {
		e := &catalog.Entries[i]
		if subject == "" || e.Discipline == subject {
			if e.School != "" && schoolNames[e.School] == "" {
				label := e.Advisor.School
				if label == "" {
					label = e.School
				}
				schoolNames[e.School] = label
			}
		}
	}

	items := []reviewItem{}
	add := func(id string, e *discipline.Entry) {
		if subject != "" && !strings.HasPrefix(id, subject+"__") {
			return
		}
		item := reviewItemFor(id, e, edits[id])
		if e == nil && item.Status == "source" {
			return
		}
		if schoolFilter != "" && strings.ToLower(item.SchoolKey) != schoolFilter && !strings.Contains(strings.ToLower(item.School), schoolFilter) {
			return
		}
		if state != "" && state != item.Status && !(state == "missing" && len(item.Missing) > 0) {
			return
		}
		if missingField != "" && !slices.Contains(item.Missing, missingField) {
			return
		}
		if query != "" && !strings.Contains(strings.ToLower(id+" "+item.Name+" "+item.School+" "+item.SchoolKey), query) {
			found := false
			for _, edit := range edits[id] {
				if edit.FieldName == "name" && edit.Decision != "release" && strings.Contains(strings.ToLower(edit.ManualValue), query) {
					found = true
				}
			}
			if !found {
				return
			}
		}
		items = append(items, item)
	}
	for id, e := range catalog.ByID {
		add(id, e)
	}
	for id := range edits {
		if catalog.ByID[id] == nil {
			add(id, nil)
		}
	}
	slices.SortFunc(items, func(a, b reviewItem) int {
		return cmp.Or(cmp.Compare(a.School, b.School), cmp.Compare(a.Name, b.Name), cmp.Compare(a.ID, b.ID))
	})
	return data{
		"items":   items[min(offset, len(items)):min(offset+50, len(items))],
		"total":   len(items),
		"schools": schoolNames,
	}, nil
}

// A decision always re-reads the raw source, never the displayed overlay.
// The ledger's primary key serializes concurrent editors even on a first edit.
func (s *Server) reviseAdvisor(tx *gorm.DB, v session, in change) (string, string, error) {
	subject, key, ok := strings.Cut(in.Target, "__")
	if !ok || key == "" || s.Catalog == nil || !slices.Contains(s.Catalog.Enabled, subject) ||
		!slices.Contains(discipline.EditableFields(), in.Field) || !slices.Contains([]string{"set", "keep", "release"}, in.Action) ||
		in.Revision == ^uint32(0) {
		return "", "", denied
	}
	c, err := discipline.ReadSource(tx, subject, s.Catalog.AllowFixtures)
	if err != nil {
		if errors.Is(err, gorm.ErrRecordNotFound) && in.Action == "release" {
			c = &discipline.Catalog{Sources: map[string]discipline.Window{}, ByID: map[string]*discipline.Entry{}}
		} else {
			return "", "", err
		}
	}
	e := c.ByID[in.Target]
	var old discipline.Revision
	res := tx.Raw(`SELECT appointment_id,field_name,revision,school_key,base_value,manual_value,decision FROM advisor_revisions
 WHERE appointment_id=? AND field_name=? ORDER BY revision DESC LIMIT 1`, in.Target, in.Field).Scan(&old)
	if res.Error != nil {
		return "", "", res.Error
	}
	if in.Revision != old.Revision || in.Source != e.SourceValue(in.Field) || in.SourceVersion != sourceVersion(c, subject) {
		return "", "", staleReview
	}
	state := old.State(e)
	school := old.SchoolKey
	if e != nil {
		school = e.School
	}
	if in.Ticket != "" {
		var count int
		if len(in.Ticket) != 32 || tx.Raw("SELECT COUNT(*) FROM feedback_tickets WHERE id=? AND correction=1 AND BINARY advisor_appointment_id=?", in.Ticket, in.Target).Row().Scan(&count) != nil || count != 1 {
			return "", "", denied
		}
	}
	switch in.Action {
	case "release":
		if state == "source" {
			return "", "", denied
		}
		in.Value = ""
	case "keep":
		if state != "conflict" {
			return "", "", denied
		}
		in.Value = old.ManualValue
	case "set":
		if e == nil || state == "orphan" || in.Value == in.Source || (state == "active" && in.Value == old.ManualValue) {
			return "", "", denied
		}
	}
	if in.Action != "release" && (!discipline.ValidEdit(in.Field, in.Value) || in.Evidence == "") {
		return "", "", denied
	}
	if in.Evidence != "" && model.SanitizeHTTPSURL(&in.Evidence) == nil {
		return "", "", denied
	}
	if err := changed(tx.Exec(`INSERT INTO advisor_revisions
  (appointment_id,field_name,revision,school_key,source_version,base_value,manual_value,decision,evidence_url,ticket_id,actor,reason)
  VALUES(?,?,?,?,?,?,?,?,?,?,?,?)`, in.Target, in.Field, old.Revision+1, school, in.SourceVersion, in.Source, in.Value, in.Action, in.Evidence, in.Ticket, v.Name, strings.TrimSpace(in.Reason))); err != nil {
		return "", "", err
	}
	if in.Ticket != "" && in.ResolveTicket {
		note := fmt.Sprintf("数据维护已完成字段 %s 修订（版本 #%d，动作 %s）。", in.Field, old.Revision+1, in.Action)
		if err := tx.Exec("INSERT INTO feedback_messages(ticket_id,source,body) VALUES(?,'note',?)", in.Ticket, note).Error; err != nil {
			return "", "", err
		}
		if err := tx.Exec("UPDATE feedback_tickets SET status='resolved',assignee=COALESCE(assignee,?),updated_at=NOW() WHERE id=?", v.Name, in.Ticket).Error; err != nil {
			return "", "", err
		}
	}
	return fmt.Sprintf("%s#%d %s", in.Field, old.Revision, state), fmt.Sprintf("%s#%d %s", in.Field, old.Revision+1, in.Action), nil
}
