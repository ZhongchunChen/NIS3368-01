package discipline

import (
	"encoding/json"

	"context"

	"database/sql"
	"database/sql/driver"
	"errors"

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
	missingErr := errors.New("Error 1146: Table 'jiaoliu.faculty_snapshots' doesn't exist")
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
		t.Fatal("expected error when faculty_snapshots table is missing")
	}
}

func TestRejectDuplicateAppointments(t *testing.T) {
	c := Catalog{Version: "cs-v2.0", First: 2022, Last: 2026}
	e := Entry{ID: "cs__a", Discipline: "cs"}
	e.Advisor.ID = "a"
	c.Entries = []Entry{e, e}
	if c.validate() == nil {
		t.Fatal("duplicate accepted")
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
		var c Catalog
		if err := json.Unmarshal([]byte(s), &c); err != nil {
			return nil, err
		}
		return &c, c.validate()
	}
	for _, invalid := range []string{strings.Replace(raw, "0.25", "-1", 1), strings.Replace(raw, "multi-v2.1", "cs-v2.0", 1), strings.Replace(raw, "2019", "2020", 1)} {
		if _, err := parse(invalid); err == nil {
			t.Fatal("accepted invalid math projection")
		}
	}
	c, err := parse(raw)
	if err != nil || c.WindowFor("math").First != 2019 || len(c.ByID) != 2 || c.ByID["math__b"].Math.AnnualCredit[2019] != .25 {
		t.Fatal(err, c)
	}
}

func TestAvailableDisciplines(t *testing.T) {
	load := func(id string, c *Catalog) error {
		e := Entry{ID: id + "__a", Discipline: id}
		e.Advisor.ID = "a"
		c.Entries = []Entry{e}
		c.Date, c.First, c.Last = "2026-12-22", 2022, 2026
		switch id {
		case "math":
			c.Version = "multi-v2.1"
			c.Sources[id] = Window{}
			return errors.New("missing related table after partial load")
		case Micro:
			c.Version = "multi-v2.2"
			c.Sources[id] = Window{} // invalid snapshot even though the query succeeded
		case Bio:
			c.Version = "multi-v2.3"
			c.Entries[0].Bio = &BioFeatures{}
			c.Sources[id] = Window{Date: "2025-12-22", First: 2021, Last: 2025, SnapshotID: strings.Repeat("a", 64)}
		}
		return nil
	}
	c, err := loadAvailable(context.Background(), []string{"cs", "math", Micro, Bio}, load)
	if err != nil || len(c.ByID) != 2 || len(c.Sources) != 2 || c.ByID["cs__a"] != &c.Entries[0] || c.ByID["bio__a"] != &c.Entries[1] || c.WindowFor("cs").First != 2022 || c.WindowFor(Bio).First != 2021 {
		t.Fatalf("bad mixed catalog: %+v, %v", c, err)
	}
	if len(c.Unavailable) != 2 || c.Unavailable["math"] != UnreadableSnapshot || c.Unavailable[Micro] != UnreadableSnapshot {
		t.Fatal(c.Unavailable)
	}
	c, err = loadAvailable(context.Background(), []string{"cs", Bio}, func(id string, c *Catalog) error {
		if id == Bio {
			return gorm.ErrRecordNotFound
		}
		return load(id, c)
	})
	if err != nil || len(c.Unavailable) != 1 || c.Unavailable[Bio] != MissingSnapshot {
		t.Fatal(err, c)
	}
	public, err := json.Marshal(c)
	if err != nil || strings.Contains(string(public), `"bio"`) {
		t.Fatal("missing snapshot status leaked into release", err, string(public))
	}
	c, err = loadAvailable(context.Background(), []string{"math", Bio}, load)
	if err != nil || len(c.ByID) != 1 || c.First != 2021 {
		t.Fatal(c, err)
	}
	_, err = loadAvailable(context.Background(), []string{"cs", "math"}, func(_ string, _ *Catalog) error { return nil })
	if !errors.Is(err, gorm.ErrRecordNotFound) {
		t.Fatal(err)
	}
	_, err = loadAvailable(context.Background(), []string{"math", "cs"}, func(id string, c *Catalog) error {
		if id == "math" {
			return load(id, c)
		}
		return nil
	})
	if err == nil || errors.Is(err, gorm.ErrRecordNotFound) {
		t.Fatal("read failure masked by an empty snapshot", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	_, err = loadAvailable(ctx, []string{"cs", Bio}, func(id string, c *Catalog) error {
		if id == Bio {
			cancel()
		}
		return load(id, c)
	})
	if !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}
