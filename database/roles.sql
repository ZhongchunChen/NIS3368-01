-- Bootstrap with the migration identity, then grant each role as the
-- corresponding service user's default role. No user passwords live here.
CREATE ROLE IF NOT EXISTS 'jl_api', 'jl_ai', 'jl_import', 'jl_publish';
GRANT SELECT ON jiaoliu.faculty_snapshots TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.schools TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty_research_evidence TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty_publications TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.publications TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty_admission_notices TO 'jl_api';
GRANT SELECT ON jiaoliu.faculty_venue_counts TO 'jl_api';
GRANT SELECT ON jiaoliu.data_releases TO 'jl_api';
GRANT SELECT ON jiaoliu.active_release TO 'jl_api';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.users TO 'jl_api';
GRANT CREATE TEMPORARY TABLES ON jiaoliu.* TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_snapshots TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.schools TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_research_evidence TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_publications TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.publications TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_admission_notices TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_venue_counts TO 'jl_import';
GRANT SELECT, INSERT ON jiaoliu.data_releases TO 'jl_publish';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.active_release TO 'jl_publish';
-- Index only immutable releases. The AI service cannot activate a version.
GRANT SELECT ON jiaoliu.data_releases TO 'jl_ai';
GRANT SELECT ON jiaoliu.active_release TO 'jl_ai';
