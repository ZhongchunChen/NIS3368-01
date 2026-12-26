package model

import "time"

// FacultySnapshot maps to the `faculty_snapshots` table in database/schema.sql.
type FacultySnapshot struct {
	SnapshotDate        time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	PublicationYearFrom uint16    `gorm:"column:publication_year_from;not null"`
	PublicationYearTo   uint16    `gorm:"column:publication_year_to;not null"`
	Manifest            JSONRaw   `gorm:"column:manifest;type:json;not null"`
}

func (FacultySnapshot) TableName() string {
	return "faculty_snapshots"
}

// School maps to the `schools` table in database/schema.sql.
type School struct {
	SnapshotDate       time.Time `gorm:"column:snapshot_date;type:date;primaryKey"`
	SchoolKey          string    `gorm:"column:school_key;type:varchar(64);primaryKey"`
	NameEN             string    `gorm:"column:name_en;type:varchar(255);not null"`
	NameZH             string    `gorm:"column:name_zh;type:varchar(255);not null"`
	ShortName          string    `gorm:"column:short_name;type:varchar(80);not null"`
	USNewsRank         uint16    `gorm:"column:us_news_rank;not null"`
	SourceRankRow      uint16    `gorm:"column:source_rank_row;not null"`
	RankSourceURL      string    `gorm:"column:rank_source_url;type:text;not null"`
	ArchiveName        string    `gorm:"column:archive_name;type:varchar(255);not null"`
	Coverage           JSONRaw   `gorm:"column:coverage;type:json;not null"`
	Programs           JSONRaw   `gorm:"column:programs;type:json;not null"`
	Sources            JSONRaw   `gorm:"column:sources;type:json;not null"`
	CSRankingsCoverage JSONRaw   `gorm:"column:csrankings_coverage;type:json;not null"`
}

func (School) TableName() string {
	return "schools"
}
