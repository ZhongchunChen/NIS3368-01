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

## v2 不可变发布

旧库先在目标库执行 `database/migrations/001_releases.sql`。新库初始化已包含这两张表。使用已校验、完整、已导入同一 MySQL 实例的归档，确认质量报告和任职列表后从仓库根目录执行。输出文件放在仓库外的私有目录。以下示例使用已配置的 MySQL 登录路径。

```sh
python3 -m database.releases --source "$SNAPSHOT" --revision r1 --output "$PRIVATE/release.json" > "$PRIVATE/stage.sql"
mysql --login-path=jiaoliu jiaoliu < "$PRIVATE/stage.sql"
```

记录命令打印的 32 位 release ID。在切换前用同一 JSON 构建独立向量集合，核对数量、抽样、模型与校验值，失败则停止。SQL 存储压缩投影，按实际文件大小检查 max_allowed_packet。禁止从累计合并行重建当日关联。激活和回退均用已验证的目标 ID，核对返回值。

```sh
python3 -m database.releases --activate "$RELEASE_ID" | mysql --login-path=jiaoliu jiaoliu
```

切换只改唯一活动指针。旧会话请求遇版本差异返回 409。保留旧投影和向量集合。停用 v2 后可用 001_rollback.sql 改名归档。日常服务只需读取发布表。主键直接定位版本，唯一索引限制日期和批次，年度计数在归档阶段预聚合。未取得真实 EXPLAIN 数据前不添加推测性业务索引。

离线建索引前停用共享同一 Chroma 目录的进程，使用与线上一致的 Python 3.12 环境、嵌入模型和 CHROMA_PERSIST_DIR。建索引会向嵌入供应商发送脱敏研究文本并产生费用，仅对已批准来源和预算执行。发布 ID 取规范 JSON 字节与批次名拼接后 SHA-256 的前 32 位，独立于 gzip 实现。worker 会复算 ID 并拒绝篡改和重复任职。MySQL 另存压缩字节的校验值。旧版缺少 batchRevision 的中间 JSON 请从完整归档重新生成并使用新批次名。

先做离线预检。此步骤只统计任职、学科、脱敏后文档数、字符总数和模型名，不连接 Chroma 或模型。字符数不能直接换算为供应商计费 token。PRIVATE 应使用绝对路径。

```sh
(cd ai && python -m worker.index_release "$PRIVATE/release.json" --dry-run)
```

在来源和预算核准后构建集合。构建完成后自动逐条回读核对。第二条命令可以单独复验已建集合，不调用模型。嵌入式 Chroma 的读取服务在构建和复验时都应保持停止。

```sh
(cd ai && python -m worker.index_release "$PRIVATE/release.json")
(cd ai && python -m worker.index_release "$PRIVATE/release.json" --verify)
```

校验包含模型名、余弦距离、规模、完整 ID 集合、归属元数据和脱敏文本 SHA-256。旧版缺少 text_sha256 的集合不能通过新校验，应使用新批次构建并保留旧版供回滚。摘要能发现映射错误与文本变化，无法证明模型实际产出的向量质量。发布前仍需人工核对来源和抽样查询。

核对输出的 ID 与条数再重启读取服务。建库中断后保留旧活动指针，新建批次进行重试，禁止把不完整集合标记为已验收。切换 SQL 仅检查投影完整性，无法代替外部向量集合的抽样检查。

## 数学试点与联合发布

数学导入与线上推荐分开切换。采集器维护 `math_current_snapshot`，v2 API 只读 `active_release` 指向的不可变投影。只运行 CS 时无需建数学表或执行 002。

1. 在已有 v2 库上先执行 `database/math_schema.sql`，再一次性执行 `database/migrations/002_math_releases.sql`。已有 CS 版本保留原日期外键。数学使用快照内容 ID 外键，联合发布同时绑定两者。每次发布使用新批次名。
2. 使用专用导入账号时，由管理员执行 `database/math_roles.sql`，将 `jl_math_import` 设为该账号的默认角色。示例库名为 jiaoliu。配置 `MATH_MYSQL_USER`、`MATH_MYSQL_PASSWORD`。API 角色无需访问数学原表。
3. 按[试点流程](../data_update/math_pilot/README.md)核验并同步同一份 snapshot.json。确认来源授权、样本范围、署名归属和任职身份。使用安装了 data_update/requirements.lock 的环境从仓库根目录执行下列命令。CS_ARCHIVE 指向已入库的完整 CS 归档，MATH_JSON 指向同一数学快照文件，PRIVATE 为私有工作目录。

```sh
python -m database.releases --source "$CS_ARCHIVE" --math-snapshot "$MATH_JSON" \
  --revision joint_001 --output "$PRIVATE/joint.json" > "$PRIVATE/joint.sql"
mysql --login-path=jiaoliu jiaoliu < "$PRIVATE/joint.sql"
(cd ai && python -m worker.index_release "$PRIVATE/joint.json" --dry-run)
```

4. 仅发数学时省略 `--source`。按上节执行向量构建、独立复验和激活，使用对应 JSON 与发布 ID。按需设置 `V2_DISCIPLINES=cs,math` 或 `math` 并重建后端。若开放学科与发布内容没有交集，目录不可用。只改当前数学快照指针不会刷新推荐。
5. 回切旧版 CS 前先确保开放范围包含 cs，再激活已验证的 CS 发布 ID。无需删除数学表。002_rollback.sql 仅用于已无任何数学发布引用的库，仍有引用时会拒绝执行。保留历史版本供复验。

`python -m unittest database.test_math_release` 使用合成署名与项目。设置 MYSQL_TEST_COMMAND 后会创建并清理独立测试库，验证采集入库、重复同步、迁移、三种发布和回切。另提供以 /jiaoliu 结尾的 TEST_MYSQL_DSN 时，会调用 Go 校验联合发布及学科开关。仅在可丢弃的测试实例执行。

## CS 自动发布

自动发布复用现有两张发布表和同一 MySQL。首次启用前确认数据库已完成 001 迁移、原始快照已入库，并保留对应的完整发布目录。不能用累积合并的业务行代替当天完整归档。测试库与实际运行库分离。仅 `APP_ENV=test` 接受 `smoke`、`mock`、`test` 三个保留的发布批次。

- **授权**　分权环境由迁移账号重放 `roles.sql`，AI 的 `jl_ai` 只读两张发布表，导入账号保留 `jl_import`，另为 `PUBLISH_MYSQL_USER` 和 `PUBLISH_MYSQL_PASSWORD` 指定已启用 `jl_publish` 的账号。未配置时复用导入凭据。AI 与 data-update 共享独立的 `V2_PUBLISH_TOKEN`，只能用于内网建索引接口。请勿放进前端或提交到 Git。
- **运行**　启用后由 data-update 调度器、run 或 sync 触发。检查质量报告和完整归档，根据内容和模型生成版本，写入不可变投影。在 AI 进程内按任职 ID、模型、脱敏文本摘要复用已有向量，增量写入独立 Chroma 集合。逐项验证集合后才有条件地切换活动指针。只有存在研究文本或论文标题的任职才生成向量。日志分别记录任职数、文档数和压缩前后字节数。保留现有压缩存储，首次全量运行时检查 SQL 十六进制载荷约为压缩体积的两倍，须低于服务器 max_allowed_packet。
- **额度**　`V2_EMBED_DAILY_DOCUMENTS` 仅限制自动发布新增的文档份数，按 AI 时区自然日计数。每份最多 4000 个字符，发送前脱敏。额度按整批新增需求预留，记录在 Chroma 持久卷内的 SQLite 文件中。发生超时或失败也不返还预留量。它不限制在线查询、套磁信、手动离线脚本或供应商实际金额。使用单个 AI 进程持有嵌入式 Chroma，禁止同时运行离线写入器。
- **故障处理**　导入与发布分别记入 history/database-update.json。索引失败不会切换指针，调度器五分钟后重试，已写入且摘要匹配的文档不再重复请求。用 `sudo docker compose logs --tail 100 ai data-update` 排查。已启用独立发布密钥时旧版定时向量同步停用。不要同时为同一批次手动触发 v1 同步。
- **回滚**　先暂停 data-update 并确认已无在途任务，再按上文使用已核验的历史 ID 执行 --activate。已记为发布成功的同一归档不会在常规轮询时重新激活。强制 sync、新快照或变更模型会再次触发发布。长期冻结时保持调度器暂停或同时取消两端的发布密钥并关闭旧版定时同步。CS 自动任务拒绝替换更新日期的发布以及数学、联合发布。切换至联合发布前应停用 CS 单独自动发布。
