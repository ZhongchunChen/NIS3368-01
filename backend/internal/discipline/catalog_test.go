package discipline

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"fmt"
	"testing"
)

func TestIntegrity(t *testing.T) {
	var b bytes.Buffer
	w := gzip.NewWriter(&b)
	w.Write([]byte(`{"rankingVersion":"cs-v2.0","firstYear":2022,"lastYear":2026,"entries":[{"disciplineId":"cs","appointmentId":"cs__a","advisor":{"id":"a"},"annual":{"2026":2}}]}`))
	w.Close()
	if _, err := decode("a", "bad", b.Bytes()); err == nil {
		t.Fatal("checksum accepted")
	}
	c, err := decode("a", fmt.Sprintf("%x", sha256.Sum256(b.Bytes())), b.Bytes())
	if err != nil || c.ByID["cs__a"].Annual[2026] != 2 {
		t.Fatal(err)
	}
}

func TestDisciplineGateRebuildsLookup(t *testing.T) {
	c := Catalog{ByID: map[string]*Entry{}, Entries: []Entry{{ID: "history__a", Discipline: "history"}, {ID: "cs__b", Discipline: "cs"}}}
	for i := range c.Entries {
		c.ByID[c.Entries[i].ID] = &c.Entries[i]
	}
	if err := c.limitTo([]string{"cs"}); err != nil {
		t.Fatal(err)
	}
	if len(c.Entries) != 1 || len(c.ByID) != 1 || c.ByID["history__a"] != nil || c.ByID["cs__b"] != &c.Entries[0] {
		t.Fatal("hidden records accessible or index stale")
	}
	if c.limitTo([]string{"history"}) == nil {
		t.Fatal("empty release should be unavailable")
	}
}
