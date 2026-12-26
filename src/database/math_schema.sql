-- Run against the existing Jiaoliu database (MySQL 8.4).
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS math_snapshots (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  observed_on DATE NOT NULL,
  captured_at DATETIME(6) NOT NULL,
  publication_year_from SMALLINT UNSIGNED NOT NULL,
  publication_year_to SMALLINT UNSIGNED NOT NULL,
  method_version VARCHAR(48) NOT NULL,
  quality JSON NOT NULL,
  imported_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_current_snapshot (
  dataset VARCHAR(16) PRIMARY KEY,
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  FOREIGN KEY (snapshot_id) REFERENCES math_snapshots (snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_programs (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  program_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  school_key VARCHAR(32) NOT NULL,
  school_name VARCHAR(160) NOT NULL,
  ror_id VARCHAR(100) NOT NULL,
  program_name VARCHAR(160) NOT NULL,
  degree VARCHAR(24) NOT NULL,
  track VARCHAR(24) NOT NULL,
  delivery VARCHAR(24) NOT NULL,
  admissions_url TEXT NOT NULL,
  facts JSON NOT NULL,
  PRIMARY KEY (snapshot_id, program_key),
  KEY math_program_filter (snapshot_id, track, degree, school_key),
  FOREIGN KEY (snapshot_id) REFERENCES math_snapshots (snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_people (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  person_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  name VARCHAR(180) NOT NULL,
  PRIMARY KEY (snapshot_id, person_key),
  KEY math_person_name (snapshot_id, name),
  FOREIGN KEY (snapshot_id) REFERENCES math_snapshots (snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_appointments (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  program_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  person_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  title VARCHAR(240) NULL,
  roster_role VARCHAR(32) NOT NULL,
  advisor_eligibility VARCHAR(24) NOT NULL,
  current_recruitment VARCHAR(24) NOT NULL,
  profile_url TEXT NULL,
  source_url TEXT NOT NULL,
  observed_at DATETIME(6) NOT NULL,
  research_interests JSON NOT NULL,
  PRIMARY KEY (snapshot_id, program_key, person_key),
  KEY math_appointment_person (snapshot_id, person_key),
  FOREIGN KEY (snapshot_id, program_key) REFERENCES math_programs (snapshot_id, program_key),
  FOREIGN KEY (snapshot_id, person_key) REFERENCES math_people (snapshot_id, person_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_works (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  work_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  doi VARCHAR(512) CHARACTER SET ascii COLLATE ascii_bin NULL,
  openalex_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  publication_year SMALLINT UNSIGNED NOT NULL,
  title TEXT NOT NULL,
  journal VARCHAR(255) NOT NULL,
  author_count SMALLINT UNSIGNED NOT NULL,
  observed_at DATETIME(6) NOT NULL,
  PRIMARY KEY (snapshot_id, work_key),
  UNIQUE KEY math_work_doi (snapshot_id, doi),
  KEY math_work_year (snapshot_id, publication_year),
  FOREIGN KEY (snapshot_id) REFERENCES math_snapshots (snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_authorships (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  work_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  byline_position SMALLINT UNSIGNED NOT NULL,
  openalex_author_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
  name VARCHAR(240) NOT NULL,
  affiliations JSON NOT NULL,
  pilot_matches JSON NOT NULL,
  PRIMARY KEY (snapshot_id, work_key, byline_position),
  FOREIGN KEY (snapshot_id, work_key) REFERENCES math_works (snapshot_id, work_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_work_topics (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  work_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  taxonomy VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  topic_code VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  topic_name VARCHAR(160) NULL,
  primary_topic BOOLEAN NOT NULL,
  source_url TEXT NOT NULL,
  PRIMARY KEY (snapshot_id, work_key, taxonomy, topic_code),
  FOREIGN KEY (snapshot_id, work_key) REFERENCES math_works (snapshot_id, work_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_rankings (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  school_key VARCHAR(32) NOT NULL,
  taxonomy VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  topic_code VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  topic_name VARCHAR(160) NOT NULL,
  fractional_score DECIMAL(18,8) NOT NULL,
  paper_count INT UNSIGNED NOT NULL,
  matched_faculty INT UNSIGNED NOT NULL,
  input_scope VARCHAR(48) NOT NULL,
  PRIMARY KEY (snapshot_id, school_key, taxonomy, topic_code),
  KEY math_ranking_order (snapshot_id, taxonomy, topic_code, fractional_score DESC),
  FOREIGN KEY (snapshot_id) REFERENCES math_snapshots (snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS math_source_checks (
  snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  source_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  source_url TEXT NOT NULL,
  source_kind VARCHAR(24) NOT NULL,
  state VARCHAR(24) NOT NULL,
  http_status SMALLINT UNSIGNED NULL,
  observed_at DATETIME(6) NULL,
  detail VARCHAR(300) NULL,
  PRIMARY KEY (snapshot_id, source_key),
  FOREIGN KEY (snapshot_id) REFERENCES math_snapshots (snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
