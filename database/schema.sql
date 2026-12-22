CREATE DATABASE IF NOT EXISTS `jiaoliu`
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE `jiaoliu`;
SET NAMES utf8mb4;
SET SESSION time_zone = '+08:00';

CREATE TABLE IF NOT EXISTS `users` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '内部自增主键（仅用于关联外键，禁止暴露给前端）',
  `public_id` CHAR(36) NOT NULL COMMENT '对外暴露的唯一用户标识（UUIDv4，用于 JWT 与接口传参）',
  `email` VARCHAR(128) NOT NULL COMMENT '登录邮箱（唯一凭证）',
  `password_hash` VARCHAR(255) NOT NULL COMMENT 'bcrypt 加盐哈希后的密码（严禁存明文）',
  `nickname` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '用户昵称',
  `avatar_url` VARCHAR(512) NOT NULL DEFAULT '' COMMENT '头像地址',
  `is_edu_verified` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否完成高校邮箱认证：0-未认证，1-已认证',
  `role` TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '角色权限：1-普通学生，2-认证学长/导师，9-系统管理员',
  `status` TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '账号状态：1-正常，2-冻结/封禁（用于拦截恶意爬虫与刷接口）',
  `ai_quota_tier` TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT 'AI 每日配额等级：1-基础版(如3次/天)，2-校园认证版(如10次/天)',
  `token_version` INT UNSIGNED NOT NULL DEFAULT 1 COMMENT 'JWT版本号，封禁或改密时自增1以使旧Token全端失效',
  `last_login_at` DATETIME NULL DEFAULT NULL COMMENT '最后登录时间',
  `last_login_ip` VARCHAR(45) NOT NULL DEFAULT '' COMMENT '最后登录IP（长度45兼容IPv6）',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '注册时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `deleted_at` DATETIME NULL DEFAULT NULL COMMENT '软删除时间（GORM 软删除标准字段，NULL 表示未删除）',

  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_public_id` (`public_id`),
  UNIQUE KEY `uk_email` (`email`),
  KEY `idx_status` (`status`),
  KEY `idx_deleted_at` (`deleted_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='平台用户账号基础表';

CREATE TABLE IF NOT EXISTS `faculty_snapshots` (
  `snapshot_date` DATE NOT NULL,
  `publication_year_from` SMALLINT UNSIGNED NOT NULL,
  `publication_year_to` SMALLINT UNSIGNED NOT NULL,
  `manifest` JSON NOT NULL COMMENT '覆盖与来源.json 原始清单',
  PRIMARY KEY (`snapshot_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='师资数据快照';

CREATE TABLE IF NOT EXISTS `schools` (
  `snapshot_date` DATE NOT NULL,
  `school_key` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `name_en` VARCHAR(255) NOT NULL,
  `name_zh` VARCHAR(255) NOT NULL,
  `short_name` VARCHAR(80) NOT NULL,
  `us_news_rank` SMALLINT UNSIGNED NOT NULL COMMENT '源资料记录的 U.S. News CS 项目名次，允许并列',
  `source_rank_row` SMALLINT UNSIGNED NOT NULL COMMENT '按源表名次与原行顺序选出的序号',
  `rank_source_url` TEXT NOT NULL,
  `archive_name` VARCHAR(255) NOT NULL,
  `coverage` JSON NOT NULL COMMENT 'coverage.json',
  `programs` JSON NOT NULL COMMENT 'programs.json，学校层面的申请入口',
  `sources` JSON NOT NULL COMMENT 'sources.json',
  `csrankings_coverage` JSON NOT NULL COMMENT 'csrankings_coverage.json',
  PRIMARY KEY (`snapshot_date`, `school_key`),
  KEY `idx_schools_rank` (`snapshot_date`, `us_news_rank`, `source_rank_row`),
  CONSTRAINT `fk_schools_snapshot` FOREIGN KEY (`snapshot_date`)
    REFERENCES `faculty_snapshots` (`snapshot_date`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='分校数据、排名来源和申请入口';

CREATE TABLE IF NOT EXISTS `faculty` (
  `snapshot_date` DATE NOT NULL,
  `faculty_id` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '来源 ID，一个学校与人的任职条目',
  `school_key` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `name` VARCHAR(255) NOT NULL,
  `title` TEXT NOT NULL,
  `role_group` VARCHAR(48) NOT NULL COMMENT '数据集任职分类',
  `scope_basis` VARCHAR(64) NOT NULL COMMENT '院系名录或 CSRankings 补录等收录依据',
  `appointment_as_of` DATE NOT NULL,
  `appointment_source_url` TEXT NOT NULL,
  `official_profile_url` TEXT NULL,
  `personal_homepage_url` TEXT NULL,
  `portrait_url` TEXT NULL,
  `dblp_pid` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT '已有身份依据的 DBLP PID',
  `dblp_indexed_total` INT UNSIGNED NULL,
  `scholar_url` TEXT NULL,
  `scholar_total_citations` INT UNSIGNED NULL,
  `scholar_observed_at` DATE NULL,
  `profile` JSON NOT NULL COMMENT 'faculty.jsonl 完整档案，含来源、别名、课题组及招生细节',
  PRIMARY KEY (`snapshot_date`, `faculty_id`),
  KEY `idx_faculty_school_role` (`snapshot_date`, `school_key`, `role_group`, `name`),
  KEY `idx_faculty_name` (`snapshot_date`, `name`),
  KEY `idx_faculty_dblp` (`snapshot_date`, `dblp_pid`),
  CONSTRAINT `fk_faculty_school` FOREIGN KEY (`snapshot_date`, `school_key`)
    REFERENCES `schools` (`snapshot_date`, `school_key`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='导师任职档案';

CREATE TABLE IF NOT EXISTS `faculty_research_evidence` (
  `snapshot_date` DATE NOT NULL,
  `faculty_id` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `evidence_kind` VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'official_topic、research_statement、curated_research、paper_topic、csrankings_area',
  `source_position` SMALLINT UNSIGNED NOT NULL COMMENT '同类证据在个人档案内的序号，从 1 开始',
  `evidence_text` VARCHAR(512) NOT NULL,
  `source_url` TEXT NULL,
  `evidence` JSON NOT NULL COMMENT '原始证据，含其他链接、会议代码或例证论文键',
  PRIMARY KEY (`snapshot_date`, `faculty_id`, `evidence_kind`, `source_position`),
  KEY `idx_research_kind_text` (`snapshot_date`, `evidence_kind`, `evidence_text`(191)),
  CONSTRAINT `fk_research_faculty` FOREIGN KEY (`snapshot_date`, `faculty_id`)
    REFERENCES `faculty` (`snapshot_date`, `faculty_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='可检索的研究方向与证据';

CREATE TABLE IF NOT EXISTS `faculty_admission_notices` (
  `snapshot_date` DATE NOT NULL,
  `faculty_id` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `source_position` SMALLINT UNSIGNED NOT NULL,
  `notice_year` SMALLINT UNSIGNED NOT NULL,
  `year_basis` VARCHAR(48) NULL COMMENT '原始年份口径，如 entry 或 application_or_academic_cycle',
  `degree` VARCHAR(48) NOT NULL,
  `status` VARCHAR(64) NOT NULL,
  `planned_min` SMALLINT UNSIGNED NULL,
  `planned_max` SMALLINT UNSIGNED NULL,
  `source_url` TEXT NOT NULL,
  `notice` JSON NOT NULL COMMENT '原始公告及注明的申请季、摘录和补充说明',
  PRIMARY KEY (`snapshot_date`, `faculty_id`, `source_position`),
  KEY `idx_admissions_filter` (`snapshot_date`, `degree`, `notice_year`, `status`),
  CONSTRAINT `fk_admissions_faculty` FOREIGN KEY (`snapshot_date`, `faculty_id`)
    REFERENCES `faculty` (`snapshot_date`, `faculty_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='已核实的导师学位招生公告';

CREATE TABLE IF NOT EXISTS `faculty_venue_counts` (
  `snapshot_date` DATE NOT NULL,
  `faculty_id` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `venue_code` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `source_count` DECIMAL(12,4) NOT NULL COMMENT '来源的五年会议计数，窗口见 faculty_snapshots',
  `source_url` TEXT NOT NULL,
  PRIMARY KEY (`snapshot_date`, `faculty_id`, `venue_code`),
  KEY `idx_venue_counts_venue` (`snapshot_date`, `venue_code`),
  CONSTRAINT `chk_venue_counts_nonnegative` CHECK (`source_count` >= 0),
  CONSTRAINT `fk_venue_counts_faculty` FOREIGN KEY (`snapshot_date`, `faculty_id`)
    REFERENCES `faculty` (`snapshot_date`, `faculty_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='来源提供的 CSRankings 会议计数';

CREATE TABLE IF NOT EXISTS `publications` (
  `snapshot_date` DATE NOT NULL,
  `dblp_key` VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `publication_year` SMALLINT UNSIGNED NOT NULL,
  `title` TEXT NOT NULL,
  `venue` VARCHAR(255) NOT NULL,
  `url` TEXT NULL,
  PRIMARY KEY (`snapshot_date`, `dblp_key`),
  KEY `idx_publications_venue_year` (`snapshot_date`, `venue`, `publication_year`),
  CONSTRAINT `fk_publications_snapshot` FOREIGN KEY (`snapshot_date`)
    REFERENCES `faculty_snapshots` (`snapshot_date`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='快照内按论文键去重。dblp_key 兼容 DBLP 及 work 前缀键';

CREATE TABLE IF NOT EXISTS `faculty_publications` (
  `snapshot_date` DATE NOT NULL,
  `faculty_id` VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `dblp_key` VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `source_metadata` JSON NULL COMMENT '多源论文保存每条署名证据、发表状态与来源，旧版仅保留差异',
  PRIMARY KEY (`snapshot_date`, `faculty_id`, `dblp_key`),
  KEY `idx_faculty_publications_work` (`snapshot_date`, `dblp_key`),
  CONSTRAINT `fk_author_works_faculty` FOREIGN KEY (`snapshot_date`, `faculty_id`)
    REFERENCES `faculty` (`snapshot_date`, `faculty_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_author_works_publication` FOREIGN KEY (`snapshot_date`, `dblp_key`)
    REFERENCES `publications` (`snapshot_date`, `dblp_key`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='导师任职档案与论文的多对多关联';
CREATE TABLE IF NOT EXISTS data_releases (
 release_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 snapshot_date DATE NOT NULL,
 batch_revision VARCHAR(64) NOT NULL,
 ranking_version VARCHAR(32) NOT NULL,
 index_collection VARCHAR(64) NOT NULL,
 projection_checksum CHAR(64) NOT NULL,
 projection LONGBLOB NOT NULL,
 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 UNIQUE KEY release_revision(snapshot_date,batch_revision),
 FOREIGN KEY(snapshot_date) REFERENCES faculty_snapshots(snapshot_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS active_release (
 slot TINYINT PRIMARY KEY CHECK(slot=1),
 release_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 activated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(release_id) REFERENCES data_releases(release_id)
) ENGINE=InnoDB;
