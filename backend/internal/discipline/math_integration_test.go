//go:build integration

package discipline

import (
	"context"
	"os"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
)

// Use a disposable database with the mixed snapshots from database.test_math_release.
func TestMixedSnapshotStore(t *testing.T) {
	dsn := os.Getenv("MATH_TEST_DSN")
	if dsn == "" {
		t.Skip("requires disposable mixed snapshots")
	}
	db, err := gorm.Open(mysql.Open(dsn))
	if err != nil {
		t.Fatal(err)
	}
	sql, err := db.DB()
	if err != nil {
		t.Fatal(err)
	}
	defer sql.Close()
	for _, tc := range []struct {
		ids  []string
		want int
	}{
		{[]string{"cs", "math", Micro}, 7}, {[]string{"cs", Micro}, 5}, {[]string{"math", Micro}, 4},
		{[]string{"cs", "math"}, 5}, {[]string{"math"}, 2}, {[]string{"cs"}, 3},
	} {
		store := Store{DB: db, Enabled: tc.ids, AllowFixtures: true}
		cat, err := store.Load(context.Background())
		if err != nil || len(cat.ByID) != tc.want {
			t.Fatal(err, tc)
		}
		for _, e := range cat.Entries {
			if e.Discipline == "math" && (e.Math.AnnualCredit[2019] != .25 || len(e.Advisor.Papers) != 1 || e.Advisor.Publications == nil || *e.Advisor.Publications != 1) {
				t.Fatal(e)
			}
		}
	}

	tx := db.Begin()
	defer tx.Rollback()
	live := Store{DB: tx, Enabled: []string{"cs"}}
	if _, err := live.Load(context.Background()); err == nil {
		t.Fatal("served mock-only snapshot")
	}
	if err := tx.Exec("UPDATE faculty_snapshots SET manifest=JSON_OBJECT()").Error; err != nil {
		t.Fatal(err)
	}
	if err := tx.Exec("UPDATE faculty SET profile=JSON_OBJECT()").Error; err != nil {
		t.Fatal(err)
	}
	before, err := live.Load(context.Background())
	if err != nil || len(before.Entries) != 3 {
		t.Fatal(err)
	}
	if err := tx.Exec("UPDATE faculty SET name='Revised' WHERE faculty_id='mit-carol-wang'").Error; err != nil {
		t.Fatal(err)
	}
	live.cached = nil
	after, err := live.Load(context.Background())
	if err != nil || before.ID == after.ID || after.ByID["cs__mit-carol-wang"].Advisor.Name != "Revised" {
		t.Fatal("stale catalog", err)
	}
}
