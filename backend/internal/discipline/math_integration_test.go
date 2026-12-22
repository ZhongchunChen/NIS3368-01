//go:build integration

package discipline

import (
	"context"
	"os"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
)

// Use a disposable database with the mixed release from database.test_math_release.
func TestMixedReleaseStore(t *testing.T) {
	dsn := os.Getenv("MATH_TEST_DSN")
	if dsn == "" {
		t.Skip("requires disposable mixed release")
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
		{[]string{"cs", "math"}, 5}, {[]string{"math"}, 2}, {[]string{"cs"}, 3},
	} {
		store := Store{DB: db, Enabled: tc.ids}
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
}
