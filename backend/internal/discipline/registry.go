package discipline

import (
	"errors"
	"slices"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/subjects"
)

// Subject is the public catalog contract. Registration order determines the
// default reporting window when the client selects several subjects.
type Subject struct {
	subjects.Spec
	load func(*Catalog, *gorm.DB, bool) error
}

var registeredSubjects = registerSubjects()

func registerSubjects() []Subject {
	loaders := map[string]func(*Catalog, *gorm.DB, bool) error{
		"cs":   (*Catalog).loadCS,
		"math": func(c *Catalog, db *gorm.DB, _ bool) error { return c.loadMath(db) },
		Micro:  func(c *Catalog, db *gorm.DB, _ bool) error { return c.loadMicro(db) },
		Bio:    func(c *Catalog, db *gorm.DB, _ bool) error { return c.loadBio(db) },
	}
	result := []Subject{}
	for _, spec := range subjects.All() {
		if loaders[spec.ID] == nil {
			panic("missing subject loader for " + spec.ID)
		}
		result = append(result, Subject{spec, loaders[spec.ID]})
	}
	if len(loaders) != len(result) {
		panic("unregistered subject loader")
	}
	return result
}

func Subjects() []Subject { return slices.Clone(registeredSubjects) }
func IDs() []string       { return subjects.IDs() }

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
