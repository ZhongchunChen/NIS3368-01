// Package discipline decodes only public advisor fields and bounded scoring features.
package discipline

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"slices"
	"sync"

	"gorm.io/gorm"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

type Entry struct {
	Math     *MathFeatures `json:"math,omitempty"`
	Title    string        `json:"officialTitle,omitempty"`
	PersonID string        `json:"personId,omitempty"`
	Books    map[int]int   `json:"annualBooks,omitempty"`
	Campus   string        `json:"campus,omitempty"`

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
	Enabled []string
	DB      *gorm.DB
	mu      sync.Mutex
	active  *Catalog
}

func (s *Store) Load(ctx context.Context) (*Catalog, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var id string
	db := s.DB.WithContext(ctx)
	if err := db.Raw("SELECT release_id FROM active_release WHERE slot=1").Row().Scan(&id); err != nil {
		return nil, err
	}
	if s.active != nil && s.active.ID == id {
		return s.active, nil
	}
	var blob []byte
	var checksum string
	if err := db.Raw("SELECT projection,projection_checksum FROM data_releases WHERE release_id=?", id).Row().Scan(&blob, &checksum); err != nil {
		return nil, err
	}
	c, err := decode(id, checksum, blob)
	if err != nil {
		return nil, err
	}
	if err = c.limitTo(s.Enabled); err != nil {
		return nil, err
	}
	s.active = c
	return c, nil
}

func decode(id, checksum string, blob []byte) (*Catalog, error) {
	if fmt.Sprintf("%x", sha256.Sum256(blob)) != checksum {
		return nil, errors.New("projection checksum mismatch")
	}
	z, err := gzip.NewReader(bytes.NewReader(blob))
	if err != nil {
		return nil, err
	}
	defer z.Close()
	raw, err := io.ReadAll(io.LimitReader(z, (128<<20)+1))
	if err != nil || len(raw) > 128<<20 {
		return nil, errors.New("invalid compressed projection")
	}
	c := &Catalog{ID: id, ByID: map[string]*Entry{}}
	if err = json.Unmarshal(raw, c); err != nil {
		return nil, err
	}
	if (c.Version != "cs-v2.0" && c.Version != "multi-v2.1") || len(c.Entries) == 0 || c.Last < c.First || c.First < 1900 || c.Last > 2200 {
		return nil, errors.New("invalid release")
	}
	for i := range c.Entries {
		e := &c.Entries[i]
		if !c.validSource(e) || e.Discipline == "" || e.Advisor.ID == "" || e.ID != e.Discipline+"__"+e.Advisor.ID || c.ByID[e.ID] != nil {
			return nil, errors.New("invalid appointment")
		}
		c.ByID[e.ID] = e
	}
	return c, nil
}

// limitTo runs once, before publishing the catalog to concurrent readers.
// Rebuild both views together, so direct ID lookups cannot bypass the gate.
func (c *Catalog) limitTo(enabled []string) error {
	if len(enabled) == 0 {
		return errors.New("no enabled discipline")
	}
	c.Entries = slices.DeleteFunc(c.Entries, func(e Entry) bool { return !slices.Contains(enabled, e.Discipline) })
	if len(c.Entries) == 0 {
		return errors.New("no published appointments for enabled disciplines")
	}
	for id := range c.Sources {
		if !slices.Contains(enabled, id) {
			delete(c.Sources, id)
		}
	}
	if len(c.Sources) == 1 {
		for _, w := range c.Sources {
			c.First, c.Last, c.Date = w.First, w.Last, w.Date
		}
	}
	clear(c.ByID)
	for i := range c.Entries {
		e := &c.Entries[i]
		c.ByID[e.ID] = e
	}
	return nil
}
