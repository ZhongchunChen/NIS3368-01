package model

import "time"

const (
	EvidenceKindOfficialTopic     = "official_topic"
	EvidenceKindResearchStatement = "research_statement"
	EvidenceKindCuratedResearch   = "curated_research"
	EvidenceKindPaperTopic        = "paper_topic"
	EvidenceKindCSRankingsArea    = "csrankings_area"
)

// Faculty maps to the `faculty` table in database/schema.sql.
type Faculty struct {
	SnapshotDate          time.Time  `gorm:"column:snapshot_date;type:date;primaryKey"`
	FacultyID             string     `gorm:"column:faculty_id;type:varchar(64);primaryKey"`
	SchoolKey             string     `gorm:"column:school_key;type:varchar(64);not null"`
	Name                  string     `gorm:"column:name;type:varchar(255);not null"`
	Title                 string     `gorm:"column:title;type:text;not null"`
	RoleGroup             string     `gorm:"column:role_group;type:varchar(48);not null"`
	ScopeBasis            string     `gorm:"column:scope_basis;type:varchar(64);not null"`
	AppointmentAsOf       time.Time  `gorm:"column:appointment_as_of;type:date;not null"`
	AppointmentSourceURL  string     `gorm:"column:appointment_source_url;type:text;not null"`
	OfficialProfileURL    *string    `gorm:"column:official_profile_url;type:text"`
	PersonalHomepageURL   *string    `gorm:"column:personal_homepage_url;type:text"`
	PortraitURL           *string    `gorm:"column:portrait_url;type:text"`
	DBLPPID               *string    `gorm:"column:dblp_pid;type:varchar(64)"`
	DBLPIndexedTotal      *uint32    `gorm:"column:dblp_indexed_total"`
	ScholarURL            *string    `gorm:"column:scholar_url;type:text"`
	ScholarTotalCitations *uint32    `gorm:"column:scholar_total_citations"`
	ScholarObservedAt     *time.Time `gorm:"column:scholar_observed_at;type:date"`
	Profile               JSONRaw    `gorm:"column:profile;type:json;not null"`
}

func (Faculty) TableName() string {
	return "faculty"
}

// FacultyResearchEvidence maps to `faculty_research_evidence` in database/schema.sql.
type FacultyResearchEvidence struct {
	SnapshotDate   time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	FacultyID      string    `gorm:"column:faculty_id;type:varchar(64);primaryKey"`
	EvidenceKind   string    `gorm:"column:evidence_kind;type:varchar(24);primaryKey"`
	SourcePosition uint16    `gorm:"column:source_position;primaryKey"`
	EvidenceText   string    `gorm:"column:evidence_text;type:varchar(512);not null"`
	SourceURL      *string   `gorm:"column:source_url;type:text"`
	Evidence       JSONRaw   `gorm:"column:evidence;type:json;not null"`
}

func (FacultyResearchEvidence) TableName() string {
	return "faculty_research_evidence"
}

// FacultyAdmissionNotice maps to `faculty_admission_notices` in database/schema.sql.
type FacultyAdmissionNotice struct {
	SnapshotDate   time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	FacultyID      string    `gorm:"column:faculty_id;type:varchar(64);primaryKey"`
	SourcePosition uint16    `gorm:"column:source_position;primaryKey"`
	NoticeYear     uint16    `gorm:"column:notice_year;not null"`
	YearBasis      *string   `gorm:"column:year_basis;type:varchar(48)"`
	Degree         string    `gorm:"column:degree;type:varchar(48);not null"`
	Status         string    `gorm:"column:status;type:varchar(64);not null"`
	PlannedMin     *uint16   `gorm:"column:planned_min"`
	PlannedMax     *uint16   `gorm:"column:planned_max"`
	SourceURL      string    `gorm:"column:source_url;type:text;not null"`
	Notice         JSONRaw   `gorm:"column:notice;type:json;not null"`
}

func (FacultyAdmissionNotice) TableName() string {
	return "faculty_admission_notices"
}

// FacultyVenueCount maps to `faculty_venue_counts` in database/schema.sql.
type FacultyVenueCount struct {
	SnapshotDate time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	FacultyID    string    `gorm:"column:faculty_id;type:varchar(64);primaryKey"`
	VenueCode    string    `gorm:"column:venue_code;type:varchar(64);primaryKey"`
	SourceCount  float64   `gorm:"column:source_count;type:decimal(12,4);not null"`
	SourceURL    string    `gorm:"column:source_url;type:text;not null"`
}

func (FacultyVenueCount) TableName() string {
	return "faculty_venue_counts"
}
