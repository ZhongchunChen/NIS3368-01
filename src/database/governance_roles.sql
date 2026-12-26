-- Apply after governance.sql and roles.sql. Only operators can append a
-- revision. Neither the public API, AI sync nor collectors can read private annotations.
GRANT SELECT(appointment_id,field_name,revision,school_key,base_value,manual_value,decision)
 ON jiaoliu.advisor_revisions TO 'jl_api', 'jl_ai';
GRANT SELECT,INSERT ON jiaoliu.advisor_revisions TO 'jl_admin';
GRANT SELECT,INSERT,UPDATE,DELETE ON jiaoliu.campus_domains TO 'jl_admin';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.ops_http_windows TO 'jl_api','jl_admin';
CREATE ROLE IF NOT EXISTS 'jl_math_import','jl_micro_import','jl_bio_import';
GRANT INSERT(discipline_id,batch,phase,scheduled) ON jiaoliu.ops_collection_events
 TO 'jl_import','jl_math_import','jl_micro_import','jl_bio_import';
GRANT SELECT ON jiaoliu.ops_collection_events TO 'jl_admin';
