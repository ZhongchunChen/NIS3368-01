GRANT SELECT (snapshot_id, observed_on, batch_no) ON jiaoliu.bio_snapshots TO 'jl_admin';
GRANT SELECT (snapshot_id, school_key, school_name, department, program_url, rotation_policy) ON jiaoliu.bio_schools TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, school_key, name, title, role_group, department, profile_url, lab_url, portrait_url, research) ON jiaoliu.bio_faculty TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, facet_kind, facet_value) ON jiaoliu.bio_faculty_facets TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, seq, evidence_kind, evidence) ON jiaoliu.bio_research_evidence TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, seq, notice) ON jiaoliu.bio_admissions TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, work_id, pmid, doi, publication_year, title, venue, url, citation) ON jiaoliu.bio_faculty_publications TO 'jl_admin';
