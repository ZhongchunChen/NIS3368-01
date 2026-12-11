-- Development fixtures only. The authoritative table definitions are in ../schema.sql.
USE `jiaoliu`;
SET NAMES utf8mb4;
SET SESSION time_zone = '+08:00';

INSERT INTO `users`
  (`public_id`, `email`, `password_hash`, `nickname`, `is_edu_verified`,
   `role`, `status`, `ai_quota_tier`, `token_version`)
VALUES
  ('11111111-1111-4111-8111-111111111111', 'student@example.test',
   '$2b$10$qvKD7py4ZI6pn/I72sBRzehGRtmF5Wk6z7G1UgznzY9Cz5DdrRXki',
   'Mock Student', 0, 1, 1, 1, 1),
  ('22222222-2222-4222-8222-222222222222', 'blocked@example.test',
   '$2b$10$qvKD7py4ZI6pn/I72sBRzehGRtmF5Wk6z7G1UgznzY9Cz5DdrRXki',
   'Blocked Student', 0, 1, 2, 1, 2);

INSERT INTO `faculty_snapshots`
  (`snapshot_date`, `publication_year_from`, `publication_year_to`, `manifest`)
VALUES
  ('2026-12-07', 2022, 2026,
   '{"mock":true,"as_of":"2026-12-07","school_count":2,"note":"Local backend fixtures"}');

INSERT INTO `schools`
  (`snapshot_date`, `school_key`, `name_en`, `name_zh`, `short_name`,
   `us_news_rank`, `source_rank_row`, `rank_source_url`, `archive_name`,
   `coverage`, `programs`, `sources`, `csrankings_coverage`)
VALUES
  ('2026-12-07', 'stanford', 'Stanford University', '斯坦福大学', 'Stanford',
   1, 1, 'https://example.test/rank', 'stanford.zip',
   '{"personnel":2}', '{}', '{"mock":true}', '{}'),
  ('2026-12-07', 'mit', 'Massachusetts Institute of Technology', '麻省理工学院', 'MIT',
   2, 2, 'https://example.test/rank', 'mit.zip',
   '{"personnel":1}', '{}', '{"mock":true}', '{}');

INSERT INTO `faculty`
  (`snapshot_date`, `faculty_id`, `school_key`, `name`, `title`,
   `role_group`, `scope_basis`, `appointment_as_of`, `appointment_source_url`,
   `official_profile_url`, `dblp_pid`, `dblp_indexed_total`,
   `scholar_url`, `scholar_total_citations`, `scholar_observed_at`, `profile`)
VALUES
  ('2026-12-07', 'stanford-alice-chen', 'stanford', 'Alice Chen', 'Associate Professor',
   'faculty', 'official_directory', '2026-12-07', 'https://example.test/stanford/alice',
   'https://example.test/stanford/alice', 'c/AliceChen1', 18,
   'https://example.test/scholar/alice', 1200, '2026-12-07',
   '{"id":"stanford-alice-chen","school_key":"stanford","name":"Alice Chen","mock":true}'),
  ('2026-12-07', 'stanford-bob-lee', 'stanford', 'Bob Lee', 'Assistant Professor',
   'faculty', 'official_directory', '2026-12-07', 'https://example.test/stanford/bob',
   'https://example.test/stanford/bob', 'l/BobLee1', 7,
   NULL, NULL, NULL,
   '{"id":"stanford-bob-lee","school_key":"stanford","name":"Bob Lee","mock":true}'),
  ('2026-12-07', 'mit-carol-wang', 'mit', 'Carol Wang', 'Professor',
   'faculty', 'official_directory', '2026-12-07', 'https://example.test/mit/carol',
   'https://example.test/mit/carol', 'w/CarolWang1', 35,
   'https://example.test/scholar/carol', 4200, '2026-12-07',
   '{"id":"mit-carol-wang","school_key":"mit","name":"Carol Wang","mock":true}');

INSERT INTO `faculty_research_evidence`
  (`snapshot_date`, `faculty_id`, `evidence_kind`, `source_position`,
   `evidence_text`, `source_url`, `evidence`)
VALUES
  ('2026-12-07', 'stanford-alice-chen', 'official_topic', 1,
   'Natural language processing', 'https://example.test/stanford/alice',
   '{"value":"Natural language processing","mock":true}'),
  ('2026-12-07', 'stanford-bob-lee', 'official_topic', 1,
   'Computer vision', 'https://example.test/stanford/bob',
   '{"value":"Computer vision","mock":true}'),
  ('2026-12-07', 'mit-carol-wang', 'official_topic', 1,
   'Robotics', 'https://example.test/mit/carol',
   '{"value":"Robotics","mock":true}');

INSERT INTO `faculty_admission_notices`
  (`snapshot_date`, `faculty_id`, `source_position`, `notice_year`,
   `year_basis`, `degree`, `status`, `planned_min`, `planned_max`,
   `source_url`, `notice`)
VALUES
  ('2026-12-07', 'stanford-alice-chen', 1, 2027, 'entry', 'PhD',
   'looking', NULL, 2, 'https://example.test/stanford/alice',
   '{"year":2027,"degree":"PhD","status":"looking","planned_max":2,"mock":true}');

INSERT INTO `faculty_venue_counts`
  (`snapshot_date`, `faculty_id`, `venue_code`, `source_count`, `source_url`)
VALUES
  ('2026-12-07', 'stanford-alice-chen', 'acl', 3.0000, 'https://example.test/csrankings'),
  ('2026-12-07', 'mit-carol-wang', 'icml', 2.0000, 'https://example.test/csrankings');

INSERT INTO `publications`
  (`snapshot_date`, `dblp_key`, `publication_year`, `title`, `venue`, `url`)
VALUES
  ('2026-12-07', 'conf/acl/Chen2025', 2025, 'Mock Language Models', 'ACL',
   'https://example.test/papers/acl-2025'),
  ('2026-12-07', 'conf/icml/Shared2026', 2026, 'Mock Shared Learning', 'ICML',
   'https://example.test/papers/icml-2026');

INSERT INTO `faculty_publications`
  (`snapshot_date`, `faculty_id`, `dblp_key`)
VALUES
  ('2026-12-07', 'stanford-alice-chen', 'conf/acl/Chen2025'),
  ('2026-12-07', 'stanford-alice-chen', 'conf/icml/Shared2026'),
  ('2026-12-07', 'mit-carol-wang', 'conf/icml/Shared2026');
