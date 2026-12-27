-- Run as a migration identity after schema.sql, on the same MySQL 8 instance.
USE jiaoliu;
SET NAMES utf8mb4;
SET @ddl = IF(EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE()
 AND table_name='users' AND column_name='email_verified_at'), 'SELECT 1',
 'ALTER TABLE users ADD email_verified_at DATETIME NULL');
PREPARE migration FROM @ddl;
EXECUTE migration;
DEALLOCATE PREPARE migration;
UPDATE users SET role=1,token_version=token_version+1 WHERE role=9;

CREATE TABLE IF NOT EXISTS campus_domains (
 domain VARCHAR(253) CHARACTER SET ascii PRIMARY KEY, school VARCHAR(160) NOT NULL
);
-- https://net.sjtu.edu.cn/wlfw/dzyj.htm
INSERT INTO campus_domains(domain,school) VALUES ('sjtu.edu.cn','上海交通大学')
ON DUPLICATE KEY UPDATE school=school;
CREATE TABLE IF NOT EXISTS mail_budget (
 day_key DATE PRIMARY KEY, used INT UNSIGNED NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS account_action_tokens (
 token_digest CHAR(64) CHARACTER SET ascii PRIMARY KEY, purpose ENUM('verify_email','password_reset','change_email') NOT NULL,
 user_id BIGINT UNSIGNED NOT NULL, email_snapshot VARCHAR(128) NOT NULL,
 expires_at DATETIME NOT NULL, consumed_at DATETIME, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 INDEX(user_id,purpose,created_at), INDEX(expires_at), FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS feedback_tickets (
 id CHAR(32) CHARACTER SET ascii PRIMARY KEY, owner_id BIGINT UNSIGNED,
 category VARCHAR(24) NOT NULL, subject VARCHAR(180) NOT NULL, advisor_appointment_id VARCHAR(255),
 status ENUM('open','processing','waiting','resolved') NOT NULL DEFAULT 'open',
 assignee VARCHAR(64), correction BOOLEAN NOT NULL DEFAULT FALSE,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
 INDEX(owner_id,updated_at), INDEX(status,updated_at), FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS feedback_messages (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY, ticket_id CHAR(32) CHARACTER SET ascii NOT NULL,
 source ENUM('user','support','email','note') NOT NULL, body TEXT NOT NULL,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, INDEX(ticket_id,created_at),
 FOREIGN KEY(ticket_id) REFERENCES feedback_tickets(id)
);
CREATE TABLE IF NOT EXISTS mail_outbox (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY, business_key CHAR(64) CHARACTER SET ascii NOT NULL UNIQUE,
 user_id BIGINT UNSIGNED NOT NULL, ticket_id CHAR(32) CHARACTER SET ascii,
 template_type ENUM('verify_email','password_reset','reply','change_email') NOT NULL,
 recipient_hash CHAR(64) CHARACTER SET ascii NOT NULL, masked VARCHAR(160) NOT NULL,
 payload_ciphertext MEDIUMBLOB, key_version VARCHAR(32) NOT NULL,
 status ENUM('pending','sending','sent','failed','unknown','cancelled','suppressed','bounced','complaint') NOT NULL DEFAULT 'pending',
 lease_until DATETIME, next_attempt_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 attempts INT UNSIGNED NOT NULL DEFAULT 0, failure VARCHAR(48), provider_msg_id VARCHAR(255) CHARACTER SET ascii UNIQUE,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, expires_at DATETIME NOT NULL,
 INDEX(status,next_attempt_at,id), INDEX(status,lease_until), INDEX(user_id,status), INDEX(expires_at)
);
CREATE TABLE IF NOT EXISTS mail_suppressions (
 email_hash CHAR(64) CHARACTER SET ascii PRIMARY KEY, masked VARCHAR(160) NOT NULL,
 -- Manual entries have no inbound receipt. Reserve receipt_id=0 for these.
 reason ENUM('hard_bounce','complaint','manual') NOT NULL, receipt_id BIGINT UNSIGNED NOT NULL,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, released_at DATETIME, released_by VARCHAR(64)
);
SET @ddl = IF(EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE()
 AND table_name='mail_suppressions' AND column_name='reason' AND column_type='enum(''hard_bounce'',''complaint'')'),
 'ALTER TABLE mail_suppressions MODIFY reason ENUM(''hard_bounce'',''complaint'',''manual'') NOT NULL, ALGORITHM=INSTANT',
 'SELECT 1');
PREPARE migration FROM @ddl;
EXECUTE migration;
DEALLOCATE PREPARE migration;
CREATE TABLE IF NOT EXISTS inbound_receipts (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY, mailbox VARCHAR(100) NOT NULL, message_id VARCHAR(255) CHARACTER SET ascii NOT NULL,
 kind VARCHAR(32) NOT NULL, disposition VARCHAR(32) NOT NULL, sender VARCHAR(128), body TEXT,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(mailbox,message_id), INDEX(disposition,created_at)
);
CREATE TABLE IF NOT EXISTS ops_metrics (
 day_key DATE NOT NULL, metric VARCHAR(64) NOT NULL, amount BIGINT NOT NULL,
 updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, PRIMARY KEY(day_key,metric)
);

CREATE DATABASE IF NOT EXISTS jl_management CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE TABLE IF NOT EXISTS jl_management.admin_accounts (
 name VARCHAR(64) PRIMARY KEY, password_hash VARBINARY(80) NOT NULL, secret VARBINARY(256) NOT NULL,
 role ENUM('support','accounts','ops','data','audit','owner') NOT NULL,
 enabled BOOLEAN NOT NULL DEFAULT TRUE, version INT NOT NULL DEFAULT 1, last_step BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jl_management.recovery_codes (
 name VARCHAR(64) NOT NULL, digest CHAR(64) NOT NULL, PRIMARY KEY(name,digest),
 FOREIGN KEY(name) REFERENCES admin_accounts(name)
);
CREATE TABLE IF NOT EXISTS jl_management.admin_audit (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY, actor VARCHAR(64) NOT NULL, target VARCHAR(255) NOT NULL,
 action VARCHAR(64) NOT NULL, reason VARCHAR(255) NOT NULL, request_id CHAR(32) NOT NULL,
 result VARCHAR(32) NOT NULL, before_state VARCHAR(128), after_state VARCHAR(128),
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 INDEX(actor,created_at),INDEX(target,created_at),INDEX(request_id),INDEX(created_at)
);

-- Successful changes only. No old addresses retained.
CREATE TABLE IF NOT EXISTS jiaoliu.email_changes (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 user_id BIGINT UNSIGNED NOT NULL,
 changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 INDEX(user_id,changed_at),
 FOREIGN KEY(user_id) REFERENCES jiaoliu.users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS jiaoliu.pending_registrations (
 email VARCHAR(128) PRIMARY KEY,
 token_digest CHAR(64) CHARACTER SET ascii NOT NULL UNIQUE,
 password_hash VARCHAR(128) NOT NULL, nickname VARCHAR(64) NOT NULL,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, expires_at DATETIME NOT NULL,
 INDEX(expires_at)
);
