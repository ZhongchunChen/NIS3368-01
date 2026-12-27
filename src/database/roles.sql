-- Bootstrap with the migration identity, then grant each role as the
-- corresponding service user's default role. No user passwords live here.
CREATE ROLE IF NOT EXISTS 'jl_api', 'jl_ai', 'jl_import';
GRANT SELECT ON jiaoliu.faculty_snapshots TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.schools TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty_research_evidence TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty_publications TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.publications TO 'jl_api', 'jl_ai';
GRANT SELECT ON jiaoliu.faculty_admission_notices TO 'jl_api';
GRANT SELECT ON jiaoliu.faculty_venue_counts TO 'jl_api';
REVOKE IF EXISTS UPDATE ON jiaoliu.users FROM 'jl_api';
GRANT SELECT, INSERT, UPDATE(email,nickname,password_hash,email_verified_at,is_edu_verified,ai_quota_tier,token_version,last_login_at,last_login_ip,updated_at,deleted_at) ON jiaoliu.users TO 'jl_api';
GRANT CREATE TEMPORARY TABLES ON jiaoliu.* TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_snapshots TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.schools TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_research_evidence TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_publications TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.publications TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_admission_notices TO 'jl_import';
GRANT SELECT, INSERT, UPDATE ON jiaoliu.faculty_venue_counts TO 'jl_import';

-- Apply mail_admin.sql first. Grant the two new roles to separate logins.
CREATE ROLE IF NOT EXISTS 'jl_admin', 'jl_mail';
GRANT SELECT ON jiaoliu.campus_domains TO 'jl_api','jl_admin';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.mail_budget TO 'jl_api','jl_admin';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.account_action_tokens TO 'jl_api';
GRANT SELECT,DELETE ON jiaoliu.account_action_tokens TO 'jl_mail';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.feedback_tickets TO 'jl_api','jl_admin';
GRANT SELECT,UPDATE ON jiaoliu.feedback_tickets TO 'jl_mail';
GRANT SELECT,INSERT ON jiaoliu.feedback_messages TO 'jl_api','jl_admin';
GRANT INSERT ON jiaoliu.feedback_messages TO 'jl_mail';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.mail_outbox TO 'jl_api';
GRANT SELECT(id,template_type,masked,status,failure,attempts,next_attempt_at,expires_at,created_at,recipient_hash),INSERT,UPDATE(next_attempt_at) ON jiaoliu.mail_outbox TO 'jl_admin';
GRANT SELECT,UPDATE ON jiaoliu.mail_outbox TO 'jl_mail';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.mail_suppressions TO 'jl_mail';
GRANT SELECT,UPDATE(released_at,released_by) ON jiaoliu.mail_suppressions TO 'jl_admin';
GRANT SELECT,INSERT,UPDATE(disposition,sender,body) ON jiaoliu.inbound_receipts TO 'jl_mail';
GRANT SELECT,UPDATE(disposition) ON jiaoliu.inbound_receipts TO 'jl_admin';
GRANT SELECT,INSERT,UPDATE ON jiaoliu.ops_metrics TO 'jl_api','jl_mail';
GRANT SELECT ON jiaoliu.ops_metrics TO 'jl_admin';
GRANT SELECT(id,public_id,nickname,email,email_verified_at,is_edu_verified,ai_quota_tier,status,deleted_at,token_version,created_at),
 UPDATE(status,token_version) ON jiaoliu.users TO 'jl_admin';
GRANT SELECT(id,email,email_verified_at,status,deleted_at) ON jiaoliu.users TO 'jl_mail';
GRANT SELECT,INSERT,UPDATE ON jl_management.admin_accounts TO 'jl_admin';
GRANT SELECT,INSERT,DELETE ON jl_management.recovery_codes TO 'jl_admin';
GRANT SELECT,INSERT ON jl_management.admin_audit TO 'jl_admin';
GRANT SELECT ON jiaoliu.faculty_snapshots TO 'jl_admin';
GRANT SELECT ON jiaoliu.schools TO 'jl_admin';
GRANT SELECT ON jiaoliu.faculty TO 'jl_admin';
GRANT SELECT ON jiaoliu.faculty_research_evidence TO 'jl_admin';
GRANT SELECT ON jiaoliu.faculty_publications TO 'jl_admin';
GRANT SELECT ON jiaoliu.publications TO 'jl_admin';
GRANT SELECT ON jiaoliu.faculty_admission_notices TO 'jl_admin';
GRANT SELECT ON jiaoliu.faculty_venue_counts TO 'jl_admin';
GRANT SELECT, INSERT ON jiaoliu.email_changes TO 'jl_api';

GRANT SELECT,INSERT,UPDATE,DELETE ON jiaoliu.pending_registrations TO 'jl_api';
GRANT SELECT(email,token_digest,expires_at),DELETE ON jiaoliu.pending_registrations TO 'jl_mail';
