//go:build integration

package discipline

import (
	"context"
	"os"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
)

func TestBioSnapshot(t *testing.T) {
	dsn := os.Getenv("BIO_TEST_DSN")
	if dsn == "" {
		t.Skip("requires database.test_bio")
	}
	db, err := gorm.Open(mysql.Open(dsn))
	if err != nil {
		t.Fatal(err)
	}
	conn, _ := db.DB()
	defer conn.Close()
	c, err := (&Store{DB: db, Enabled: []string{Bio}}).Load(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	st := c.ByID[Bio+"__stanford-bio-0001"]
	uw := c.ByID[Bio+"__uw-bio-0001"]
	if len(c.Entries) != 2 || c.Version != "multi-v2.3" || st == nil || uw == nil {
		t.Fatalf("unexpected bio catalog: len=%d version=%s", len(c.Entries), c.Version)
	}
	if st.Bio == nil || st.Bio.PaperScope != "profile_selection" || st.Advisor.Publications != nil || st.Advisor.Citations != nil {
		t.Fatalf("unexpected bio metrics: %+v", st)
	}
	if len(st.Fields) != 1 || len(st.Bio.Facets["model_organisms"]) != 1 || len(st.Advisor.Admissions) != 1 || len(st.Advisor.Papers) != 1 {
		t.Fatalf("unexpected stanford bio fields: %+v", st)
	}
	if uw.Bio == nil || len(uw.Bio.Facets["model_organisms"]) != 1 || len(uw.Advisor.Admissions) != 0 || len(uw.Advisor.Papers) != 1 {
		t.Fatalf("unexpected uw bio fields: %+v", uw)
	}
}
