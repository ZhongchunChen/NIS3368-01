-- Install in the existing application database. The latest committed batch wins within a day.
CREATE TABLE IF NOT EXISTS bio_snapshots (
  batch_no BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  snapshot_id CHAR(64) NOT NULL UNIQUE,
  observed_on DATE NOT NULL,
  manifest JSON NOT NULL,
  coverage JSON NOT NULL,
  KEY latest (observed_on, batch_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS bio_schools (
  snapshot_id CHAR(64) NOT NULL,
  school_key VARCHAR(64) NOT NULL,
  school_name VARCHAR(255) NOT NULL,
  department VARCHAR(255) NOT NULL,
  program_url TEXT NULL,
  rotation_policy JSON NULL,
  PRIMARY KEY(snapshot_id, school_key),
  FOREIGN KEY(snapshot_id) REFERENCES bio_snapshots(snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS bio_faculty (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  school_key VARCHAR(64) NOT NULL,
  name VARCHAR(255) NOT NULL,
  title VARCHAR(512) NOT NULL,
  role_group VARCHAR(32) NOT NULL,
  department VARCHAR(255) NOT NULL,
  profile_url TEXT NOT NULL,
  lab_url TEXT NULL,
  portrait_url TEXT NULL,
  research TEXT NOT NULL,
  dossier JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id),
  KEY by_school(snapshot_id, school_key, faculty_id),
  FOREIGN KEY(snapshot_id, school_key) REFERENCES bio_schools(snapshot_id, school_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS bio_faculty_facets (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  facet_kind ENUM('subfields','model_organisms','biological_systems','research_methods','disease_focus') NOT NULL,
  facet_value VARCHAR(128) NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, facet_kind, facet_value),
  KEY by_facet(snapshot_id, facet_kind, facet_value, faculty_id),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES bio_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS bio_research_evidence (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  seq INT UNSIGNED NOT NULL,
  evidence_kind ENUM('topic','statement','facet') NOT NULL,
  evidence JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, seq),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES bio_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS bio_admissions (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  seq INT UNSIGNED NOT NULL,
  notice JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, seq),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES bio_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS bio_publications (
  snapshot_id CHAR(64) NOT NULL,
  work_id VARCHAR(128) NOT NULL,
  PRIMARY KEY(snapshot_id, work_id),
  FOREIGN KEY(snapshot_id) REFERENCES bio_snapshots(snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Profile-selected representative works only (scope=profile_selection), never a full multi-year count.
CREATE TABLE IF NOT EXISTS bio_faculty_publications (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  work_id VARCHAR(128) NOT NULL,
  pmid VARCHAR(16) NULL,
  doi VARCHAR(256) NULL,
  publication_year SMALLINT UNSIGNED NULL,
  title TEXT NULL,
  venue VARCHAR(255) NULL,
  url TEXT NULL,
  citation TEXT NOT NULL,
  attribution JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, work_id),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES bio_faculty(snapshot_id, faculty_id),
  FOREIGN KEY(snapshot_id, work_id) REFERENCES bio_publications(snapshot_id, work_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
