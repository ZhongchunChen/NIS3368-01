-- Install in the existing application database. The latest committed batch wins within a day.
CREATE TABLE IF NOT EXISTS micro_snapshots (
  batch_no BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  snapshot_id CHAR(64) NOT NULL UNIQUE,
  observed_on DATE NOT NULL,
  manifest JSON NOT NULL,
  coverage JSON NOT NULL,
  KEY latest (observed_on, batch_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_schools (
  snapshot_id CHAR(64) NOT NULL,
  school_key VARCHAR(64) NOT NULL,
  school_name VARCHAR(255) NOT NULL,
  PRIMARY KEY(snapshot_id, school_key),
  FOREIGN KEY(snapshot_id) REFERENCES micro_snapshots(snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_faculty (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  school_key VARCHAR(64) NOT NULL,
  name VARCHAR(255) NOT NULL,
  title VARCHAR(512) NOT NULL,
  profile_url TEXT,
  tier ENUM('both','direct','papers','label') NOT NULL,
  research TEXT NOT NULL,
  dossier JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id),
  KEY by_school(snapshot_id, school_key, faculty_id),
  FOREIGN KEY(snapshot_id, school_key) REFERENCES micro_schools(snapshot_id, school_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_faculty_topics (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  topic_code VARCHAR(24) NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, topic_code),
  KEY by_topic(snapshot_id, topic_code, faculty_id),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES micro_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_research_evidence (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  seq INT UNSIGNED NOT NULL,
  evidence JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, seq),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES micro_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_admissions (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  seq INT UNSIGNED NOT NULL,
  notice JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, seq),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES micro_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_publications (
  snapshot_id CHAR(64) NOT NULL,
  work_id VARCHAR(384) NOT NULL,
  PRIMARY KEY(snapshot_id, work_id),
  FOREIGN KEY(snapshot_id) REFERENCES micro_snapshots(snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- The crawler chooses a version per individual. Never transfer another author's evidence.
CREATE TABLE IF NOT EXISTS micro_faculty_publications (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  work_id VARCHAR(384) NOT NULL,
  publication_year SMALLINT UNSIGNED NOT NULL,
  kind ENUM('published','preprint','other') NOT NULL,
  title TEXT NOT NULL,
  url TEXT,
  tags JSON NOT NULL,
  attribution JSON NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, work_id),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES micro_faculty(snapshot_id, faculty_id),
  FOREIGN KEY(snapshot_id, work_id) REFERENCES micro_publications(snapshot_id, work_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS micro_citation_observations (
  snapshot_id CHAR(64) NOT NULL,
  faculty_id VARCHAR(64) NOT NULL,
  provider VARCHAR(32) NOT NULL,
  total BIGINT UNSIGNED NOT NULL,
  observed_on DATE,
  url TEXT NOT NULL,
  PRIMARY KEY(snapshot_id, faculty_id, provider),
  FOREIGN KEY(snapshot_id, faculty_id) REFERENCES micro_faculty(snapshot_id, faculty_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
