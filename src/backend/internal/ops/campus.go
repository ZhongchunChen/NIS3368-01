package ops

import (
	"net/http"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"

	"gorm.io/gorm"
)

var campusDomainOK = regexp.MustCompile(`^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$`)

func validCampusDomain(domain string) bool {
	return len(domain) >= 4 && len(domain) <= 253 && campusDomainOK.MatchString(domain)
}

func validSchoolLabel(school string) bool {
	if !utf8.ValidString(school) || strings.TrimSpace(school) != school || strings.IndexFunc(school, unicode.IsControl) >= 0 {
		return false
	}
	n := utf8.RuneCountInString(school)
	return n >= 1 && n <= 160
}

func (s *Server) readCampus(db *gorm.DB, r *http.Request, offset int) (any, error) {
	q := strings.TrimSpace(r.URL.Query().Get("q"))
	if len(q) > 160 {
		return nil, denied
	}
	if q == "" {
		return rows(db, "SELECT domain,school FROM campus_domains ORDER BY school,domain LIMIT 50 OFFSET ?", offset)
	}
	escaped := strings.NewReplacer(`\`, `\\`, `%`, `\%`, `_`, `\_`).Replace(strings.ToLower(q))
	like := "%" + escaped + "%"
	return rows(db, `SELECT domain,school FROM campus_domains
 WHERE LOWER(domain) LIKE ? ESCAPE '\\' OR LOWER(school) LIKE ? ESCAPE '\\'
 ORDER BY school,domain LIMIT 50 OFFSET ?`, like, like, offset)
}

func (s *Server) campusChange(tx *gorm.DB, in change) (string, string, error) {
	domain := strings.ToLower(strings.TrimSpace(in.Target))
	if !validCampusDomain(domain) {
		return "", "", denied
	}
	var existing string
	res := tx.Raw("SELECT school FROM campus_domains WHERE domain=? FOR UPDATE", domain).Scan(&existing)
	if res.Error != nil {
		return "", "", res.Error
	}
	hasExisting := res.RowsAffected == 1

	switch in.Action {
	case "upsert":
		school := strings.TrimSpace(in.Value)
		if !validSchoolLabel(school) {
			return "", "", denied
		}
		if hasExisting {
			if existing == school {
				return "", "", denied
			}
			return existing, school, changed(tx.Exec("UPDATE campus_domains SET school=? WHERE domain=?", school, domain))
		}
		return "none", school, changed(tx.Exec("INSERT INTO campus_domains(domain,school) VALUES(?,?)", domain, school))
	case "delete":
		if !hasExisting {
			return "", "", denied
		}
		return existing, "deleted", changed(tx.Exec("DELETE FROM campus_domains WHERE domain=?", domain))
	default:
		return "", "", denied
	}
}
