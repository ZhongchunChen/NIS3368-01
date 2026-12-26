-- Apply after rankings_schema.sql and roles.sql.
-- Least-privilege grants for independent subject ranking tables and manual job queue.
CREATE ROLE IF NOT EXISTS 'jl_api', 'jl_admin', 'jl_import', 'jl_ranking_import';

-- Application API: read-only access to published rankings and canonical school mappings.
GRANT SELECT ON jiaoliu.canonical_schools TO 'jl_api';
GRANT SELECT ON jiaoliu.school_aliases TO 'jl_api';
GRANT SELECT ON jiaoliu.ranking_releases TO 'jl_api';
GRANT SELECT ON jiaoliu.school_subject_rankings TO 'jl_api';

-- Admin panel: read rankings/jobs, enqueue allowlisted manual jobs, and promote/reject staged releases.
GRANT SELECT ON jiaoliu.canonical_schools TO 'jl_admin';
GRANT SELECT ON jiaoliu.school_aliases TO 'jl_admin';
GRANT SELECT ON jiaoliu.school_subject_rankings TO 'jl_admin';
GRANT SELECT, UPDATE(status, published_at, published_by) ON jiaoliu.ranking_releases TO 'jl_admin';
GRANT SELECT, INSERT, UPDATE(status, approved_by, approved_at) ON jiaoliu.ranking_update_jobs TO 'jl_admin';

-- Data-update ranking importer: stage releases, maintain aliases, and poll/complete pending jobs.
GRANT SELECT, INSERT, UPDATE ON jiaoliu.canonical_schools TO 'jl_import', 'jl_ranking_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.school_aliases TO 'jl_import', 'jl_ranking_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.ranking_releases TO 'jl_import', 'jl_ranking_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.school_subject_rankings TO 'jl_import', 'jl_ranking_import';
GRANT SELECT, UPDATE ON jiaoliu.ranking_update_jobs TO 'jl_import', 'jl_ranking_import';
