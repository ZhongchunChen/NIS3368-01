-- Only after reverting to CS and separately archiving and removing math releases.
-- Reject rollback while ANY row references math. Never erase source bindings.
ALTER TABLE data_releases ADD CONSTRAINT release_cs_only CHECK (math_snapshot_id IS NULL);
ALTER TABLE data_releases
  DROP CHECK release_cs_only, DROP CHECK release_has_source, DROP FOREIGN KEY release_math_fk,
  DROP INDEX math_release_revision, DROP COLUMN math_snapshot_id, MODIFY snapshot_date DATE NOT NULL;
