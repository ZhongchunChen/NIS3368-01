CREATE TABLE IF NOT EXISTS data_releases (
 release_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 snapshot_date DATE NOT NULL,
 batch_revision VARCHAR(64) NOT NULL,
 ranking_version VARCHAR(32) NOT NULL,
 index_collection VARCHAR(64) NOT NULL,
 projection_checksum CHAR(64) NOT NULL,
 projection LONGBLOB NOT NULL,
 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 UNIQUE KEY release_revision(snapshot_date,batch_revision),
 FOREIGN KEY(snapshot_date) REFERENCES faculty_snapshots(snapshot_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS active_release (
 slot TINYINT PRIMARY KEY CHECK(slot=1),
 release_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 activated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(release_id) REFERENCES data_releases(release_id)
) ENGINE=InnoDB;
