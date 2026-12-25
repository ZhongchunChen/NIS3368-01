-- Optional after math_schema.sql. Assign as default role of a dedicated updater.
CREATE ROLE IF NOT EXISTS 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_snapshots TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_current_snapshot TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_programs TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_people TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_appointments TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_works TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_authorships TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_work_topics TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_rankings TO 'jl_math_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.math_source_checks TO 'jl_math_import';

CREATE ROLE IF NOT EXISTS 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.math_snapshots TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.math_programs TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.math_appointments TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.math_people TO 'jl_api';
GRANT SELECT ON jiaoliu.math_works TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.math_authorships TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.math_work_topics TO 'jl_api';
