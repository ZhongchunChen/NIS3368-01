// Package discipline decodes only public advisor fields and bounded scoring features.
package discipline

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sync"
	"time"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

type Entry struct {
	Bio      *BioFeatures   `json:"bio,omitempty"`
	Micro    *MicroFeatures `json:"microelectronics,omitempty"`
	Math     *MathFeatures  `json:"math,omitempty"`
	Title    string         `json:"officialTitle,omitempty"`
	PersonID string         `json:"personId,omitempty"`
	Books    map[int]int    `json:"annualBooks,omitempty"`
	Campus   string         `json:"campus,omitempty"`

	ID         string           `json:"appointmentId"`
	Discipline string           `json:"disciplineId"`
	School     string           `json:"schoolKey"`
	Rank       int              `json:"schoolRank"`
	Fields     []string         `json:"fields"`
	Advisor    model.AdvisorDTO `json:"advisor"`
	Annual     map[int]int      `json:"annual"`
	Multi      bool             `json:"multi"`
	Research   string           `json:"research"`
}

type Catalog struct {
	Sources map[string]Window `json:"sources,omitempty"`
	ID      string            `json:"-"`
	Date    string            `json:"snapshotDate"`
	Version string            `json:"rankingVersion"`
	First   int               `json:"firstYear"`
	Last    int               `json:"lastYear"`
	Entries []Entry           `json:"entries"`
	ByID    map[string]*Entry `json:"-"`
}

type Store struct {
	AllowFixtures bool
	Enabled       []string
	DB            *gorm.DB
	mu            sync.Mutex
	cached        *Catalog
	expires       time.Time
}

func (s *Store) Load(ctx context.Context) (*Catalog, error) {
	if s == nil || s.DB == nil {
		return nil, errors.New("snapshot store unavailable")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.cached != nil && time.Now().Before(s.expires) {
		return s.cached, nil
	}
	c := &Catalog{Version: "cs-v2.0", Sources: map[string]Window{}, ByID: map[string]*Entry{}}
	err := s.DB.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if slices.Contains(s.Enabled, "cs") {
			if err := c.loadCS(tx, s.AllowFixtures); err != nil {
				return err
			}
		}
		if slices.Contains(s.Enabled, "math") {
			if err := c.loadMath(tx); err != nil {
				return err
			}
		}
		if slices.Contains(s.Enabled, Micro) {
			if err := c.loadMicro(tx); err != nil {
				return err
			}
		}
		if slices.Contains(s.Enabled, Bio) {
			return c.loadBio(tx)
		}
		return nil
	}, &sql.TxOptions{ReadOnly: true, Isolation: sql.LevelRepeatableRead})
	if err != nil {
		return nil, err
	}
	if err = c.validate(); err != nil {
		return nil, err
	}
	// Keep the client contract for stale match sessions. There is no SQL version pointer.
	h := sha256.New()
	if err = json.NewEncoder(h).Encode(c); err != nil {
		return nil, err
	}
	c.ID = fmt.Sprintf("%x", h.Sum(nil)[:16])
	s.cached = c
	s.expires = time.Now().Add(time.Minute)
	return c, nil
}

func (c *Catalog) validate() error {
	if len(c.Entries) == 0 {
		return gorm.ErrRecordNotFound
	}
	if c.Version == "multi-v2.1" || c.Version == "multi-v2.2" || c.Version == "multi-v2.3" {
		w, ok := c.Sources["cs"]
		if !ok {
			w, ok = c.Sources["math"]
			if !ok {
				w, ok = c.Sources[Micro]
				if !ok {
					w = c.Sources[Bio]
				}
			}
		}
		c.First, c.Last, c.Date = w.First, w.Last, w.Date
	}
	if c.First < 1900 || c.Last < c.First || c.Last > 2200 {
		return errors.New("invalid snapshot window")
	}
	c.ByID = make(map[string]*Entry, len(c.Entries))
	for i := range c.Entries {
		e := &c.Entries[i]
		if !c.validSource(e) || e.Advisor.ID == "" || e.ID != e.Discipline+"__"+e.Advisor.ID || c.ByID[e.ID] != nil {
			return errors.New("invalid appointment")
		}
		c.ByID[e.ID] = e
	}
	return nil
}
