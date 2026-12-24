-- Independent school identity & multi-provider subject ranking schema.
-- Install in the existing jiaoliu database (MySQL 8.4).
-- Decouples annual subject rankings from daily/weekly faculty snapshots.
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS canonical_schools (
  canonical_school_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  canonical_name VARCHAR(255) NOT NULL,
  ror_id VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin NULL,
  country_code CHAR(2) CHARACTER SET ascii NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_canonical_schools_ror (ror_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT='跨学科统一院校主表';

CREATE TABLE IF NOT EXISTS school_aliases (
  source_system VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '学科或榜单来源：cs/math/microelectronics/bio/usnews_grad/csrankings/openalex/gras/qs_subject',
  raw_key VARCHAR(255) NOT NULL COMMENT '来源侧校键或归一化校名',
  canonical_school_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  PRIMARY KEY (source_system, raw_key),
  KEY idx_school_aliases_canonical (canonical_school_id),
  CONSTRAINT fk_school_aliases_canonical FOREIGN KEY (canonical_school_id)
    REFERENCES canonical_schools (canonical_school_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT='各学科校键与榜单校名映射表';

CREATE TABLE IF NOT EXISTS ranking_releases (
  release_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  provider ENUM('usnews_grad','csrankings','openalex','gras','qs_subject') NOT NULL,
  discipline_id ENUM('cs','math','microelectronics','bio') NOT NULL,
  edition_year SMALLINT UNSIGNED NOT NULL,
  subject_code VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  subject_label VARCHAR(160) NOT NULL COMMENT '展示口径简称或原学科名，如 CS / EE / Math / Bio',
  scope_note VARCHAR(255) NOT NULL DEFAULT '' COMMENT '口径说明，如宽口径 EE 榜或 OpenAlex 科研产出口径',
  status ENUM('staged','published','superseded','rejected') NOT NULL DEFAULT 'staged',
  origin ENUM('import','manual') NOT NULL DEFAULT 'import',
  source_url TEXT NULL,
  row_count INT UNSIGNED NOT NULL DEFAULT 0,
  diff_summary JSON NULL COMMENT '与上一已发布版本相比的新增/变动/移除统计',
  observed_at DATETIME NOT NULL,
  published_at DATETIME NULL,
  published_by VARCHAR(64) NULL,
  KEY idx_ranking_releases_active (provider, discipline_id, status, edition_year, published_at),
  KEY idx_ranking_releases_recent (status, observed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT='学科排名版本与发布状态表';

CREATE TABLE IF NOT EXISTS school_subject_rankings (
  release_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  canonical_school_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider ENUM('usnews_grad','csrankings','openalex','gras','qs_subject') NOT NULL,
  discipline_id ENUM('cs','math','microelectronics','bio') NOT NULL,
  edition_year SMALLINT UNSIGNED NOT NULL,
  rank_min SMALLINT UNSIGNED NOT NULL,
  rank_max SMALLINT UNSIGNED NOT NULL,
  rank_display VARCHAR(32) NOT NULL COMMENT '展示名次，支持并列(=5)和区间(51-75)',
  is_tied TINYINT(1) NOT NULL DEFAULT 0,
  score DECIMAL(12,4) NULL,
  raw_school_name VARCHAR(255) NOT NULL,
  source_url TEXT NULL,
  origin ENUM('import','manual') NOT NULL DEFAULT 'import',
  PRIMARY KEY (release_id, canonical_school_id),
  KEY idx_ssr_lookup (provider, discipline_id, edition_year, rank_min, rank_max),
  KEY idx_ssr_school (canonical_school_id, discipline_id, provider),
  CONSTRAINT chk_ssr_rank_bounds CHECK (rank_min >= 1 AND rank_max >= rank_min),
  CONSTRAINT fk_ssr_release FOREIGN KEY (release_id)
    REFERENCES ranking_releases (release_id) ON DELETE CASCADE,
  CONSTRAINT fk_ssr_school FOREIGN KEY (canonical_school_id)
    REFERENCES canonical_schools (canonical_school_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT='独立多榜单学科院校排名明细表';

CREATE TABLE IF NOT EXISTS ranking_update_jobs (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  provider ENUM('usnews_grad','csrankings','openalex','gras','qs_subject') NOT NULL,
  discipline_id ENUM('cs','math','microelectronics','bio') NOT NULL,
  edition_year SMALLINT UNSIGNED NOT NULL,
  mode ENUM('collect','csv_import') NOT NULL DEFAULT 'collect',
  payload_csv MEDIUMTEXT NULL COMMENT '受限 CSV 载荷，适用于 USN/QS 年度核对导入或人工修订',
  status ENUM('pending','running','staged','published','failed','cancelled') NOT NULL DEFAULT 'pending',
  requested_by VARCHAR(64) NOT NULL,
  request_reason VARCHAR(255) NOT NULL,
  release_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  diff_summary JSON NULL,
  error_message VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at DATETIME NULL,
  finished_at DATETIME NULL,
  approved_by VARCHAR(64) NULL,
  approved_at DATETIME NULL,
  KEY idx_ranking_jobs_queue (status, created_at),
  KEY idx_ranking_jobs_provider (provider, discipline_id, edition_year, created_at),
  CONSTRAINT fk_ranking_jobs_release FOREIGN KEY (release_id)
    REFERENCES ranking_releases (release_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT='管理面板手动触发的排名更新任务队列（不自动定时执行）';
