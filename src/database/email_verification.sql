-- Existing installations only. Append new enum values without changing existing IDs.
USE jiaoliu;
SET NAMES utf8mb4;
ALTER TABLE account_action_tokens MODIFY purpose ENUM('verify_email','password_reset','change_email') NOT NULL;
ALTER TABLE mail_outbox MODIFY template_type ENUM('verify_email','password_reset','reply','change_email') NOT NULL;
-- https://net.sjtu.edu.cn/wlfw/dzyj.htm
INSERT INTO campus_domains(domain,school) VALUES ('sjtu.edu.cn','上海交通大学')
ON DUPLICATE KEY UPDATE school=school;

UPDATE users u LEFT JOIN campus_domains d ON BINARY d.domain=LOWER(SUBSTRING_INDEX(u.email,'@',-1))
SET u.is_edu_verified=(u.email_verified_at IS NOT NULL AND d.domain IS NOT NULL),
    u.ai_quota_tier=IF(u.email_verified_at IS NOT NULL AND d.domain IS NOT NULL,2,1)
WHERE u.deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS jiaoliu.pending_registrations (
 email VARCHAR(128) PRIMARY KEY,
 token_digest CHAR(64) CHARACTER SET ascii NOT NULL UNIQUE,
 password_hash VARCHAR(128) NOT NULL, nickname VARCHAR(64) NOT NULL,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, expires_at DATETIME NOT NULL,
 INDEX(expires_at)
);
