-- Run against the application database. Revisions are append-only. A new
-- snapshot never updates this ledger or needs a foreign key into its history.
CREATE TABLE IF NOT EXISTS advisor_revisions (
  appointment_id VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  field_name ENUM('name','title','officialProfile','portraitUrl','directions') NOT NULL,
  revision INT UNSIGNED NOT NULL,
  school_key VARCHAR(255) NOT NULL,
  source_version VARCHAR(80) NOT NULL,
  base_value TEXT NOT NULL,
  manual_value TEXT NOT NULL,
  decision ENUM('set','keep','release') NOT NULL,
  evidence_url VARCHAR(2048) NOT NULL,
  ticket_id VARCHAR(32) CHARACTER SET ascii NOT NULL DEFAULT '',
  actor VARCHAR(64) NOT NULL,
  reason VARCHAR(255) NOT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (appointment_id,field_name,revision),
  INDEX (created_at),
  CHECK (revision > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Rolling upgrade for databases created before portraitUrl governance was added.
SET @gov_ddl = IF(
  EXISTS(
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'advisor_revisions'
      AND column_name = 'field_name'
      AND column_type NOT LIKE '%portraitUrl%'
  ),
  'ALTER TABLE advisor_revisions MODIFY COLUMN field_name ENUM(''name'',''title'',''officialProfile'',''portraitUrl'',''directions'') NOT NULL',
  'SELECT 1'
);
PREPARE gov_migration FROM @gov_ddl;
EXECUTE gov_migration;
DEALLOCATE PREPARE gov_migration;

-- Five-minute UTC buckets. Only aggregate counts cross process boundaries.
CREATE TABLE IF NOT EXISTS ops_http_windows (
  bucket BIGINT UNSIGNED NOT NULL,
  service ENUM('backend','admin','ai') NOT NULL,
  requests BIGINT UNSIGNED NOT NULL,
  client_errors BIGINT UNSIGNED NOT NULL,
  server_errors BIGINT UNSIGNED NOT NULL,
  elapsed_ms BIGINT UNSIGNED NOT NULL,
  le100 BIGINT UNSIGNED NOT NULL,
  le500 BIGINT UNSIGNED NOT NULL,
  le2000 BIGINT UNSIGNED NOT NULL,
  le10000 BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (bucket,service)
) ENGINE=InnoDB;

-- Append only. No exception messages, URLs or profile data are sent by jobs.
CREATE TABLE IF NOT EXISTS ops_collection_events (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  discipline_id VARCHAR(32) CHARACTER SET ascii NOT NULL,
  batch VARCHAR(100) CHARACTER SET ascii NOT NULL,
  phase VARCHAR(32) CHARACTER SET ascii NOT NULL,
  scheduled BOOLEAN NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (discipline_id,id), INDEX (created_at)
) ENGINE=InnoDB;
