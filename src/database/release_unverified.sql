-- Manual migration identity only. Set @release_id (public UUID), @inactive_before
-- and @release_reason in this connection AFTER checking for meaningful use.
-- A missing parameter or ineligible account yields zero rows. Never scheduled.
USE jiaoliu;
START TRANSACTION;
SET @candidate=NULL;
SELECT u.id INTO @candidate FROM users u
 WHERE u.public_id=@release_id AND u.deleted_at IS NULL AND u.status=1
 AND u.email_verified_at IS NULL AND u.is_edu_verified=0 AND u.ai_quota_tier=1
 AND u.created_at<@inactive_before AND @inactive_before<NOW()
 AND (u.last_login_at IS NULL OR u.last_login_at<=u.created_at)
 AND CHAR_LENGTH(TRIM(@release_reason)) BETWEEN 1 AND 255
 AND NOT EXISTS(SELECT 1 FROM feedback_tickets t WHERE t.owner_id=u.id)
 AND NOT EXISTS(SELECT 1 FROM account_action_tokens a WHERE a.user_id=u.id AND a.expires_at>NOW())
 FOR UPDATE;
INSERT INTO jl_management.admin_audit(actor,target,action,reason,request_id,result,before_state,after_state)
 SELECT LEFT(USER(),64),public_id,'release_unverified',@release_reason,REPLACE(UUID(),'-',''),'ok','unverified','deleted'
 FROM users WHERE id=@candidate;
UPDATE account_action_tokens SET consumed_at=NOW() WHERE user_id=@candidate AND consumed_at IS NULL;
UPDATE mail_outbox SET status='cancelled',payload_ciphertext=NULL,lease_until=NULL
 WHERE user_id=@candidate AND status IN ('sending','pending','unknown');
UPDATE users SET email=CONCAT('del.',UNIX_TIMESTAMP(),'.',public_id,'@deleted.invalid'),
 deleted_at=NOW(),token_version=token_version+1 WHERE id=@candidate;
SELECT ROW_COUNT() AS released;
COMMIT;
