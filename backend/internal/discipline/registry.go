package discipline

import (
	"errors"
	"slices"

	"gorm.io/gorm"
)

// Subject is the public catalog contract. Registration order determines the
// default reporting window when the client selects several subjects.
type Subject struct {
	ID                        string
	Name                      string
	HasCitations, HasActivity bool
	load                      func(*Catalog, *gorm.DB, bool) error
}

var registeredSubjects = []Subject{
	{"cs", "计算机科学", true, true, (*Catalog).loadCS},
	{"math", "数学", false, true, func(c *Catalog, db *gorm.DB, _ bool) error { return c.loadMath(db) }},
	{Micro, "微电子（Microelectronics）", false, true, func(c *Catalog, db *gorm.DB, _ bool) error { return c.loadMicro(db) }},
	{Bio, "生物学（Biology）", false, false, func(c *Catalog, db *gorm.DB, _ bool) error { return c.loadBio(db) }},
}

func Subjects() []Subject { return slices.Clone(registeredSubjects) }

func IDs() []string {
	ids := make([]string, len(registeredSubjects))
	for i, s := range registeredSubjects {
		ids[i] = s.ID
	}
	return ids
}

func Lookup(id string) (Subject, bool) {
	for _, s := range registeredSubjects {
		if s.ID == id {
			return s, true
		}
	}
	return Subject{}, false
}

// ReadSource reads one unmodified discipline in the caller's transaction.
// Operators use this to recheck the actual source before accepting a revision.
func ReadSource(tx *gorm.DB, id string, fixtures bool) (*Catalog, error) {
	s, ok := Lookup(id)
	if !ok {
		return nil, errors.New("unknown discipline")
	}
	c := &Catalog{Version: "cs-v2.0", Sources: map[string]Window{}}
	if err := s.load(c, tx, fixtures); err != nil {
		return nil, err
	}
	if err := c.validate(); err != nil {
		return nil, err
	}
	return c, nil
}
