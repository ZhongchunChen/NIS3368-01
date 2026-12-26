-- Apply once after math_schema.sql and 001_releases.sql. Existing CS rows stay valid.
ALTER TABLE data_releases
  MODIFY snapshot_date DATE NULL,
  ADD COLUMN math_snapshot_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  ADD UNIQUE KEY math_release_revision (math_snapshot_id, batch_revision),
  ADD CONSTRAINT release_math_fk FOREIGN KEY (math_snapshot_id) REFERENCES math_snapshots(snapshot_id),
  ADD CONSTRAINT release_has_source CHECK (snapshot_date IS NOT NULL OR math_snapshot_id IS NOT NULL);
