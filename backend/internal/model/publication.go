package model

import "time"

// Publication maps to the `publications` table in database/schema.sql.
type Publication struct {
	Kind            string    `gorm:"column:work_kind;->;-:migration"`
	SnapshotDate    time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	DBLPKey         string    `gorm:"column:dblp_key;type:varchar(255);primaryKey"`
	PublicationYear uint16    `gorm:"column:publication_year;not null"`
	Title           string    `gorm:"column:title;type:text;not null"`
	Venue           string    `gorm:"column:venue;type:varchar(255);not null"`
	URL             *string   `gorm:"column:url;type:text"`
}

func (Publication) TableName() string {
	return "publications"
}

// FacultyPublication maps to the `faculty_publications` join table in database/schema.sql.
type FacultyPublication struct {
	SnapshotDate   time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	FacultyID      string    `gorm:"column:faculty_id;type:varchar(64);primaryKey"`
	DBLPKey        string    `gorm:"column:dblp_key;type:varchar(255);primaryKey"`
	SourceMetadata JSONRaw   `gorm:"column:source_metadata;type:json"`
}

func (FacultyPublication) TableName() string {
	return "faculty_publications"
}
