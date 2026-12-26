//go:build integration

package discipline

import (
	"context"
	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	"os"
	"testing"
)

func TestMicroSnapshot(t *testing.T) {
	dsn := os.Getenv("MICRO_TEST_DSN")
	if dsn == "" {
		t.Skip("requires database.test_micro")
	}
	db, err := gorm.Open(mysql.Open(dsn))
	if err != nil {
		t.Fatal(err)
	}
	conn, _ := db.DB()
	defer conn.Close()
	c, err := (&Store{DB: db, Enabled: []string{Micro}}).Load(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	e := c.ByID[Micro+"__example-0"]
	if len(c.Entries) != 32 || c.First != 2022 || e == nil || len(e.Fields) != 2 || len(e.Micro.Sources) != 1 || len(e.Micro.Published) != 1 || len(e.Advisor.Admissions) != 1 || len(e.Advisor.CitationSources) != 1 || e.Advisor.Citations != nil {
		t.Fatal(e)
	}
}
