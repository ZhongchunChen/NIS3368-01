package discipline

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"strings"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
)

type failingSQLDriver struct{ err error }

func (d failingSQLDriver) Open(string) (driver.Conn, error) { return failingSQLConn{err: d.err}, nil }

type failingSQLConn struct{ err error }

func (c failingSQLConn) Prepare(string) (driver.Stmt, error) { return nil, c.err }
func (c failingSQLConn) Close() error                        { return nil }
func (c failingSQLConn) Begin() (driver.Tx, error)           { return nil, c.err }

type failingConnector struct{ err error }

func (c failingConnector) Connect(context.Context) (driver.Conn, error) {
	return failingSQLConn{err: c.err}, nil
}
func (c failingConnector) Driver() driver.Driver { return failingSQLDriver{err: c.err} }

func TestStoreLoadMissingTableReturnsErrorWithoutPanic(t *testing.T) {
	missingErr := errors.New("Error 1146: Table 'jiaoliu.active_release' doesn't exist")
	sqlDB := sql.OpenDB(failingConnector{err: missingErr})
	defer sqlDB.Close()

	db, err := gorm.Open(
		mysql.New(mysql.Config{
			Conn:                      sqlDB,
			SkipInitializeWithVersion: true,
		}),
		&gorm.Config{
			PrepareStmt: true,
			Logger:      gormlogger.Default.LogMode(gormlogger.Silent),
		},
	)
	if err != nil {
		t.Fatalf("open stub gorm db: %v", err)
	}
	store := &Store{DB: db, Enabled: []string{"cs"}}
	if _, err := store.Load(context.Background()); err == nil {
		t.Fatal("expected error when active_release table is missing")
	}
}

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

func TestMixedProjection(t *testing.T) {
	raw := `{"rankingVersion":"multi-v2.1","firstYear":2022,"lastYear":2026,
 "sources":{"math":{"firstYear":2019,"lastYear":2025,"snapshotDate":"2026-12-22","snapshotId":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
 "cs":{"firstYear":2022,"lastYear":2026,"snapshotDate":"2026-12-07"}},
 "entries":[{"disciplineId":"cs","appointmentId":"cs__a","advisor":{"id":"a"}},
 {"disciplineId":"math","appointmentId":"math__b","personId":"math:p","advisor":{"id":"b"},"annual":{"2019":1},
 "math":{"programKey":"pure","track":"pure","delivery":"campus","degree":"ms","role":"core","scope":"openalex_sample","annualCredit":{"2019":0.25}}}]}`
	parse := func(s string) (*Catalog, error) {
		var buf bytes.Buffer
		z := gzip.NewWriter(&buf)
		z.Write([]byte(s))
		z.Close()
		return decode("id", fmt.Sprintf("%x", sha256.Sum256(buf.Bytes())), buf.Bytes())
	}
	for _, invalid := range []string{strings.Replace(raw, "0.25", "-1", 1), strings.Replace(raw, "multi-v2.1", "cs-v2.0", 1), strings.Replace(raw, "2019", "2020", 1)} {
		if _, err := parse(invalid); err == nil {
			t.Fatal("accepted invalid math projection")
		}
	}
	c, err := parse(raw)
	if err != nil || c.limitTo([]string{"math"}) != nil || c.First != 2019 || c.Last != 2025 || c.Date != "2026-12-22" || c.ByID["cs__a"] != nil || c.ByID["math__b"].Math.AnnualCredit[2019] != .25 {
		t.Fatal(err, c)
	}
}
