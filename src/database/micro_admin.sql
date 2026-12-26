GRANT SELECT (snapshot_id, observed_on, batch_no) ON jiaoliu.micro_snapshots TO 'jl_admin';
GRANT SELECT (snapshot_id, school_key, school_name) ON jiaoliu.micro_schools TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, school_key, name, title, profile_url, tier, research) ON jiaoliu.micro_faculty TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, topic_code) ON jiaoliu.micro_faculty_topics TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, seq, evidence) ON jiaoliu.micro_research_evidence TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, seq, notice) ON jiaoliu.micro_admissions TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, work_id, publication_year, kind, title, url, tags) ON jiaoliu.micro_faculty_publications TO 'jl_admin';
GRANT SELECT (snapshot_id, faculty_id, provider, total, observed_on, url) ON jiaoliu.micro_citation_observations TO 'jl_admin';
