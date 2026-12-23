# 交留数据库

本模块定义平台账号表和导师资料库的 MySQL 结构，并提供导师资料的校验和导入脚本。

- [`schema.sql`](schema.sql) 创建 `jiaoliu` 数据库和 9 张空表，包括用户、学校、导师、研究方向、招生公告、会议计数和论文关联。
- [`init_mysql.py`](init_mysql.py) 读取并校验学校资料包，执行同目录的 `schema.sql`，再将导师数据写入 MySQL。

## 建表和导入

导入需要 Python 3.9+、`mysql` 客户端和 MySQL 8.0.19+。在 MySQL 8.4.10 上验证过建表、全量导入和导入失败回滚。连接账号需要建库、建表和创建外键的权限，以及导入表上的 `SELECT`、`INSERT`、`UPDATE` 和库上的 `CREATE TEMPORARY TABLES` 权限。

以下命令在项目根目录运行。`--dry-run` 离线校验数据，`--schema-only` 创建空库和表，省略两者则执行建表和导入。

```powershell
python .\database\init_mysql.py --dry-run
python .\database\init_mysql.py --schema-only --host 127.0.0.1 --port 3306 --user root --password
python .\database\init_mysql.py --host 127.0.0.1 --port 3306 --user root --password
```

`--password` 由 MySQL 客户端提示输入。可以用 `--login-path` 读取 `mysql_config_editor` 中配置的连接，或用 `--mysql-client` 指定客户端路径。脚本默认使用 `jiaoliu` 库和项目根目录的数据，支持通过 `--database` 和 `--data-dir` 指定目标库和资料目录。资料目录须包含 `覆盖与来源.json` 和 `分校压缩包/`。

也可从项目根目录用 MySQL 客户端直接执行建表 SQL。

```bash
mysql --default-character-set=utf8mb4 --host=127.0.0.1 --user=root -p < ./database/schema.sql
```

脚本在连接 MySQL 前核对总清单、分校覆盖、导师 ID 和论文关联。每次导入在一个 InnoDB 事务中合并同一日期的导师快照。学校、导师、论文、导师与论文关联和会议汇总按主键执行 MySQL 原生 upsert，已有记录在输入缺项时保留。研究证据和招生公告按原始 JSON 内容去重，再追加到已有编号之后。同日重复导入不会追加相同记录，其他日期的快照及账号独立保存。SQL 错误会回滚本次导入。

## 导入自动更新产物

Compose 的 `data-update` 服务在 Asia/Shanghai 时区每日 23:59 自动采集并写入已初始化的 MySQL。从仓库根目录手动启动和补导入分别使用以下命令。

```sh
docker compose run --rm data-update run
docker compose run --rm data-update sync
```

校验后的快照保存在运行目录下的 `history/latest/美国CS研究生Top30/`。如果 MySQL 在宿主机上另行部署，可以将该目录传给 `init_mysql.py --data-dir`。 [采集与定时更新文档](../data_update/README.md)

导入使用总清单的快照年份读取向前五个自然年的论文文件，例如快照年份为 2027 时读取 `publications_2023_2027.jsonl`。会议计数仅从同年份区间的来源字段提取，其他区间的历史值保存在原始导师 JSON 中。

上游在部分来源暂时不可用时会沿用上次核实的导师档案。关联与查询使用本轮发布的 `snapshot_date`，个人档案原有的观测日期保存在 `profile.as_of`。

## 数据表与口径

| 表 | 用途 |
| --- | --- |
| `users` | 以账号表设计 `users.md` 为基础，保存平台账号、JWT 版本、最后登录 IP 和时间。 |
| `faculty_snapshots` | 快照日期、统计年份窗口、`覆盖与来源.json` 原始清单。 |
| `schools` | 学校中英文名称、来源名次、覆盖统计、官方申请入口、CSRankings 对照和来源。并列名次保留。 |
| `faculty` | 一条记录对应一份「学校 × 任职人员」档案，保存姓名、职称、任职依据、主页、DBLP 和 Scholar 字段。完整 `profile` 包含别名、实验室、成员、暑研与访学说明、历史招生数据等。 |
| `faculty_research_evidence` | 院系标签、研究原文、人工摘要、论文题名方向、CSRankings 会议领域和对应依据。 |
| `faculty_admission_notices` | 已核实的学位招生公告，包括学位、年份、年份口径、状态、计划名额和来源。 |
| `faculty_venue_counts` | 数据源已有的 CSRankings 会议计数，含会议代码、来源和快照。 |
| `publications`、`faculty_publications` | 快照内按 `dblp_key` 去重的论文与导师的多对多对应。同一论文有不同元数据时，优先使用本轮核实的 DBLP 记录，并将其他版本保存在对应关联的 `source_metadata`。 |

快照 `2026-12-07` 包含 30 所学校、3,612 条导师档案、53,172 篇去重论文、67,281 条导师论文关联。主数据从 ZIP 内的 `faculty.jsonl`、`publications_2022_2026.jsonl` 及学校级 JSON 导入。

关联导师数据时同时使用 `snapshot_date` 和 `faculty_id`。联合任职按学校保留各自档案，同一学校汇总论文时用 `COUNT(DISTINCT dblp_key)`。引用数、名额等缺失值保留为 `NULL`。院系声明、题名推断方向和会议领域各自保留原始证据。学校名次沿用原资料的 U.S. News 底表，DBLP 论文篇数和来源会议计数可用于检索、统计和排序展示。CSRankings 官方评分涉及合著者调整和跨领域聚合，这里保留来源数据和普通计数口径。 [CSRankings 计分规则](https://csrankings.org/faq.html)

`users.email` 的唯一索引覆盖软删除账号。按 `users.md`，注销时若需允许同邮箱重新注册，由应用在同一事务内写入 `deleted_at` 并改写邮箱，改写值须符合 128 字符列长。应用连接应分别对齐 MySQL 会话时区 `+08:00` 与 Go 时间解析位置 `Asia/Shanghai`。

`users.token_version` 默认值为 `1`。封禁或改密时由后端随账号更新递增版本号，鉴权时核对令牌版本和当前账号版本。JWT 状态由后端的 Redis 维护，IP 审计走 Nginx。`users.last_login_ip` 和 `users.last_login_at` 分别记录最后一次登录的 IP 和时间。

## 查询示例

在指定快照中找 Stanford 的 NLP 导师，按姓名分页。方向条件可以替换为应用绑定的搜索词。

```sql
SELECT f.faculty_id, f.name, f.title, f.official_profile_url
FROM faculty AS f
WHERE f.snapshot_date = '2026-12-07'
  AND f.school_key = 'stanford'
  AND EXISTS (
    SELECT 1
    FROM faculty_research_evidence AS e
    WHERE e.snapshot_date = f.snapshot_date AND e.faculty_id = f.faculty_id
      AND (e.evidence_text LIKE '%natural language processing%'
           OR e.evidence_text LIKE '%自然语言处理%')
  )
ORDER BY f.name, f.faculty_id
LIMIT 25;
```

按学校统计 2022–2026 年的 ICML 去重论文数。仅统计有该会议论文的学校，校内合著计一篇。

```sql
SELECT s.school_key, s.name_en, COUNT(DISTINCT p.dblp_key) AS paper_count
FROM publications AS p
JOIN faculty_publications AS fp
  ON fp.snapshot_date = p.snapshot_date AND fp.dblp_key = p.dblp_key
JOIN faculty AS f
  ON f.snapshot_date = fp.snapshot_date AND f.faculty_id = fp.faculty_id
JOIN schools AS s
  ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key
WHERE p.snapshot_date = '2026-12-07'
  AND p.publication_year BETWEEN 2022 AND 2026
  AND p.venue = 'ICML'
GROUP BY s.school_key, s.name_en
ORDER BY paper_count DESC, s.school_key;
```

按学位和年份查询来源明确将 2027 年标为入学年的博士招生公告。

```sql
SELECT f.school_key, f.name, a.status, a.planned_min, a.planned_max, a.source_url
FROM faculty_admission_notices AS a
JOIN faculty AS f
  ON f.snapshot_date = a.snapshot_date AND f.faculty_id = a.faculty_id
WHERE a.snapshot_date = '2026-12-07'
  AND a.degree = 'PhD' AND a.notice_year = 2027 AND a.year_basis = 'entry'
  AND a.status IN ('looking', 'confirmed_recruiting')
ORDER BY f.school_key, f.name;
```

## 导师目录与向量同步

CS 使用最新的非测试 `faculty_snapshots.snapshot_date`。Go 在只读事务中批量读取导师、院校、研究证据、招生和论文归属，按任职统计年度成果。目录在进程内缓存 60 秒，过期后按需刷新。当天补导沿用业务表的合并语义，归属撤销需在源表纠正。数据导入提交后无需另行发布，浏览和结构化评分不等待向量索引。

- **旧库升级**　重建 backend、ai、data-update 即可。已有 `active_release`、`data_releases` 和旧 Chroma 集合保留原样，服务不再读取。历史迁移 001 和 002 仅供维护旧部署，新库不执行。旧版指针回滚随之移除，如需恢复数据请使用已验证的业务库备份。
- **测试数据**　只在独立测试库加载 seed.sql。新版目录仅在 Go 的 APP_ENV=test 允许带 mock 标记的 CS 快照与导师。AI 后台同步跳过标记的模拟档案。
- **接口兼容**　releaseId 仍为 32 位十六进制字符串，来自当前目录内容摘要。它用于识别过期的重排、翻页和起草请求。收到 409 时刷新目录并重新匹配。
- **向量更新**　AI 默认每 300 秒轮询，和 v1 共用 Chroma 集合。CS 按快照日期与导师 ID 检索，数学按快照 ID 与项目任职 ID 检索。模型和脱敏文本相同的向量可跨日期复用。新日期的候选向量尚未齐备时回退到关键词匹配，不扣语义匹配日额度。同日修订到下一次同步前可能短暂使用旧向量。
- **费用**　V2_EMBED_DAILY_DOCUMENTS 限制后台索引每天新增的文档份数，默认 0。每份至多 4000 字符，按 AI 时区自然日计算，调用前按小批次预留。计数存放在 Chroma 持久卷，失败也保留已预留量。它不限制用户查询或供应商的实际金额。不要并行运行离线写入器。
- **验证**　`sudo ./scripts/deploy_cs.sh` 会对照 CS 的两个目录。可用 `sudo docker compose logs --tail 100 ai` 查看后台同步。手动触发同步见根目录 README。

## 数学试点

初始化 math_schema.sql，按需执行 roles.sql 和 math_roles.sql，导入数学试点数据后设置 V2_DISCIPLINES=cs,math 或 math，重建 backend 和 ai。两个服务按 captured_at 和 snapshot_id 选择最新的 journal-fractional-v1 快照，保留独立的七年统计窗口、项目任职和按合作者及机构数折算的成果。数学采集工具原有的 math_current_snapshot 仅供采集侧使用。仅运行 CS 时无需数学表。

使用 MYSQL_TEST_COMMAND 指向隔离测试实例运行 `python3 -m unittest database.test_math_release`。同时提供以 /jiaoliu 结尾的 TEST_MYSQL_DSN 时，会在临时库中验证 Go 的 CS、数学、混合目录及同日变更。
