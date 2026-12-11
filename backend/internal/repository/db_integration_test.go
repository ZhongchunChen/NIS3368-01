//go:build integration

package repository

import (
	"context"
	"os"
	"testing"

	"go.uber.org/zap"

	"github.com/ZhongchunChen/NIS3368-01/backend/internal/config"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

func TestMySQLIntegration_SchemaAndMockSeed(t *testing.T) {
	dsn := os.Getenv("TEST_MYSQL_DSN")
	if dsn == "" {
		dsn = "jiaoliu:mock-password@tcp(127.0.0.1:3307)/jiaoliu?charset=utf8mb4&parseTime=true&loc=Asia%2FShanghai&time_zone=%27%2B08%3A00%27"
	}

	cfg, err := config.LoadFromEnv(func(key string) (string, bool) {
		switch key {
		case "APP_ENV":
			return "test", true
		case "MYSQL_DSN":
			return dsn, true
		default:
			return "", false
		}
	})
	if err != nil {
		t.Fatalf("LoadFromEnv: %v", err)
	}

	db, err := OpenMySQL(context.Background(), cfg, zap.NewNop())
	if err != nil {
		t.Fatalf("OpenMySQL against mock MySQL failed: %v", err)
	}
	defer func() {
		if closeErr := CloseMySQL(db); closeErr != nil {
			t.Errorf("CloseMySQL: %v", closeErr)
		}
	}()

	// 1. Readiness ping check
	if err := PingMySQL(db)(context.Background()); err != nil {
		t.Fatalf("PingMySQL failed: %v", err)
	}

	// 2. Verify session time_zone aligns with database/schema.sql (+08:00)
	var sessionTZ string
	if err := db.Raw("SELECT @@session.time_zone").Scan(&sessionTZ).Error; err != nil {
		t.Fatalf("query session time_zone: %v", err)
	}
	if sessionTZ != "+08:00" {
		t.Errorf("session time_zone = %q, want +08:00", sessionTZ)
	}

	// 3. Verify all 9 schema tables scan cleanly into Go models
	var users []model.User
	if err := db.Order("id ASC").Find(&users).Error; err != nil {
		t.Fatalf("query users: %v", err)
	}
	if len(users) < 2 {
		t.Fatalf("expected at least 2 seeded users, got %d", len(users))
	}

	var snapshots []model.FacultySnapshot
	if err := db.Order("snapshot_date DESC").Find(&snapshots).Error; err != nil {
		t.Fatalf("query faculty_snapshots: %v", err)
	}
	if len(snapshots) == 0 {
		t.Fatalf("expected seeded faculty_snapshots")
	}
	snapDate := snapshots[0].SnapshotDate

	var schools []model.School
	if err := db.Where("snapshot_date = ?", snapDate).Order("us_news_rank ASC").Find(&schools).Error; err != nil {
		t.Fatalf("query schools: %v", err)
	}
	if len(schools) < 2 {
		t.Fatalf("expected at least 2 seeded schools, got %d", len(schools))
	}
	schoolNames := make(map[string]string, len(schools))
	for _, s := range schools {
		schoolNames[s.SchoolKey] = s.NameEN
	}

	var faculties []model.Faculty
	if err := db.Where("snapshot_date = ?", snapDate).Order("faculty_id ASC").Find(&faculties).Error; err != nil {
		t.Fatalf("query faculty: %v", err)
	}
	if len(faculties) < 3 {
		t.Fatalf("expected at least 3 seeded faculty rows, got %d", len(faculties))
	}

	var alice, bob *model.Faculty
	for i := range faculties {
		switch faculties[i].FacultyID {
		case "stanford-alice-chen":
			alice = &faculties[i]
		case "stanford-bob-lee":
			bob = &faculties[i]
		}
	}
	if alice == nil || bob == nil {
		t.Fatalf("expected seeded stanford-alice-chen and stanford-bob-lee")
	}

	// 4. Verify nullable fields on stanford-bob-lee stay nil (never 0)
	if bob.ScholarTotalCitations != nil {
		t.Errorf("bob.ScholarTotalCitations = %v, want nil", *bob.ScholarTotalCitations)
	}
	if bob.ScholarURL != nil || bob.ScholarObservedAt != nil {
		t.Errorf("expected nil scholar URL and observed_at for bob")
	}

	// 5. Verify remaining 5 tables scan cleanly and build AdvisorDTO for Alice
	var evidence []model.FacultyResearchEvidence
	if err := db.Where("snapshot_date = ? AND faculty_id = ?", snapDate, alice.FacultyID).Find(&evidence).Error; err != nil {
		t.Fatalf("query faculty_research_evidence: %v", err)
	}
	var notices []model.FacultyAdmissionNotice
	if err := db.Where("snapshot_date = ? AND faculty_id = ?", snapDate, alice.FacultyID).Find(&notices).Error; err != nil {
		t.Fatalf("query faculty_admission_notices: %v", err)
	}
	var venueCounts []model.FacultyVenueCount
	if err := db.Where("snapshot_date = ? AND faculty_id = ?", snapDate, alice.FacultyID).Find(&venueCounts).Error; err != nil {
		t.Fatalf("query faculty_venue_counts: %v", err)
	}
	if len(venueCounts) == 0 {
		t.Errorf("expected seeded venue counts for %s", alice.FacultyID)
	}

	var links []model.FacultyPublication
	if err := db.Where("snapshot_date = ? AND faculty_id = ?", snapDate, alice.FacultyID).Find(&links).Error; err != nil {
		t.Fatalf("query faculty_publications: %v", err)
	}
	if len(links) != 2 {
		t.Errorf("expected 2 faculty_publications links for %s, got %d", alice.FacultyID, len(links))
	}

	var pubs []model.Publication
	if err := db.Table("publications AS p").
		Select("p.*").
		Joins("JOIN faculty_publications AS fp ON fp.snapshot_date = p.snapshot_date AND fp.dblp_key = p.dblp_key").
		Where("fp.snapshot_date = ? AND fp.faculty_id = ?", snapDate, alice.FacultyID).
		Find(&pubs).Error; err != nil {
		t.Fatalf("query joined publications: %v", err)
	}

	dto := model.BuildAdvisorDTO(*alice, schoolNames[alice.SchoolKey], evidence, notices, pubs)
	if dto.School != "Stanford University" {
		t.Errorf("dto.School = %q, want Stanford University", dto.School)
	}
	if dto.Citations == nil || *dto.Citations != 1200 {
		t.Errorf("dto.Citations = %v, want 1200", dto.Citations)
	}
	if dto.Publications == nil || *dto.Publications != 2 {
		t.Errorf("dto.Publications = %v, want 2", dto.Publications)
	}
	if len(dto.Admissions) != 1 || dto.Admissions[0].PlannedMin != nil || dto.Admissions[0].PlannedMax == nil || *dto.Admissions[0].PlannedMax != 2 {
		t.Errorf("unexpected admissions projection: %+v", dto.Admissions)
	}
}
