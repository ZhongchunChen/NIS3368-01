# 交留数据库

本模块定义平台账号表和导师资料库的 MySQL 结构，并提供导师资料的校验和导入脚本。

- 主站账号功能还需要 [`mail_admin.sql`](mail_admin.sql)。在 `schema.sql` 之后、`roles.sql` 之前由迁移用户执行，见[部署与验收手册](../backend/docs/mail-admin.md)。
- [`schema.sql`](schema.sql) 创建 `jiaoliu` 数据库和 9 张空表，包括用户、学校、导师、研究方向、招生公告、会议计数和论文关联。
- [`init_mysql.py`](init_mysql.py) 读取并校验学校资料包，执行同目录的 `schema.sql`，再将导师数据写入 MySQL。

## 建表和导入

导入需要 Python 3.9+、`mysql` 客户端和 MySQL 8.0.19+。在 MySQL 8.4.10 上验证过建表、全量导入和导入失败回滚。连接账号需要建库、建表和创建外键的权限，以及导入表上的 `SELECT`、`INSERT`、`UPDATE` 和库上的 `CREATE TEMPORARY TABLES` 权限。

以下命令在源码目录（仓库内的 `src/`）运行。`--dry-run` 离线校验数据，`--schema-only` 创建空库和表，省略两者则执行建表和导入。

```powershell
python .\database\init_mysql.py --dry-run
python .\database\init_mysql.py --schema-only --host 127.0.0.1 --port 3306 --user root --password
python .\database\init_mysql.py --host 127.0.0.1 --port 3306 --user root --password
```

`--password` 由 MySQL 客户端提示输入。可以用 `--login-path` 读取 `mysql_config_editor` 中配置的连接，或用 `--mysql-client` 指定客户端路径。脚本默认使用 `jiaoliu` 库和源码目录（仓库内的 `src/`）的数据，支持通过 `--database` 和 `--data-dir` 指定目标库和资料目录。资料目录须包含 `覆盖与来源.json` 和 `分校压缩包/`。

也可从源码目录（仓库内的 `src/`）用 MySQL 客户端直接执行建表 SQL。

```bash
mysql --default-character-set=utf8mb4 --host=127.0.0.1 --user=root -p < ./database/schema.sql
```

脚本在连接 MySQL 前核对总清单、分校覆盖、导师 ID 和论文关联。每次导入在一个 InnoDB 事务中合并同一日期的导师快照。学校、导师、论文、导师与论文关联和会议汇总按主键执行 MySQL 原生 upsert，已有记录在输入缺项时保留。研究证据和招生公告按原始 JSON 内容去重，再追加到已有编号之后。同日重复导入不会追加相同记录，其他日期的快照及账号独立保存。SQL 错误会回滚本次导入。

## 导入自动更新产物

Compose 的 `data-update` 统一管理四科。请先阅读[建表、账号与调度说明](../data_update/README.md#docker-四学科统一更新)。使用 `run --all` 全量采集并入库，使用 `sync --all` 复核并导入最近一次手动采集。以下不带学科参数的兼容命令仅操作 CS 增量发布包。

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
- **验证**　`sudo ../scripts/deploy_cs.sh` 会对照 CS 的两个目录。可用 `sudo docker compose logs --tail 100 ai` 查看后台同步。手动触发同步见根目录 README。

## 数学试点

初始化 math_schema.sql，按需执行 roles.sql 和 math_roles.sql，导入有效数学快照后默认可见。数学向量同步需显式启用 `MATH_VECTOR_SYNC_ENABLED=true`。两个服务按 captured_at 和 snapshot_id 选择最新的 journal-fractional-v1 快照，保留独立的七年统计窗口、项目任职和按合作者及机构数折算的成果。数学采集工具原有的 math_current_snapshot 仅供采集侧使用。仅运行 CS 时无需数学表。

使用 MYSQL_TEST_COMMAND 指向隔离测试实例运行 `python3 -m unittest database.test_math_release`。同时提供以 /jiaoliu 结尾的 TEST_MYSQL_DSN 时，会在临时库中验证 Go 的 CS、数学、混合目录及同日变更。

## 微电子

微电子使用同库独立的九张 `micro_*` 表。未建表时目录会跳过微电子。现有 CS 和数学表不需要变更。下面的命令从源码目录（仓库内的 `src/`）执行，假设本地 MySQL 已配置管理员和导入者两个 login path，目标库为 `jiaoliu`。

```bash
mysql --login-path=admin jiaoliu < database/micro_schema.sql
mysql --login-path=admin jiaoliu < database/micro_roles.sql
```

角色脚本针对默认库名。更换数据库时同步修改授权对象。管理员将 `jl_micro_import`、`jl_api`、`jl_ai` 分别设为导入、Go 和 AI 账号的默认角色。核对实际权限并撤销既有宽泛授权。AI 仅需快照标识、研究文本和论文标题等字段。原始档案和署名记录不授予在线服务读取权限。

### 全量导入和对账

使用 [采集工具](../data_update/README.md)完整运行后生成的“微电子导师库”目录。导入器读取根目录的 `覆盖与来源.json`、`覆盖率.json`、`faculty.jsonl` 和 `publications.jsonl`。不解压分校 ZIP，不叠加 DBLP 子集。仅主页包、显式跨学科包、重复署名、孤立记录、未知标签和数量不符的批次会被拒绝。按实际部署路径替换以下变量。

```bash
data=/path/to/微电子导师库
python3 -m database.import_micro "$data"
python3 -m database.import_micro "$data" --apply --login-path micro
```

第一条只做离线校验并输出批次摘要、分校人数、署名数、去重成果数、证据等级、方向分布、带日期的有效引用数及来源告警数。逐校与采集报告核对，关注未覆盖学校及领域分布变化。在隔离库验收后再向目标库执行第二条。数据库写入采用单事务，命令结束前核对九表行数。重复导入相同内容时跳过写入并再次对账。并发提交同一批次时唯一键保证不会产生两份数据，失败方可重试校验。

每个快照内，`micro_publications` 仅保存去重作品键。采集器按作者选择论文版本，因此标题、年份、类型、链接、主题和署名证据保存在 `micro_faculty_publications`，同一导师的同一成果仅保留一次。原始记录保留供纠错。跨学科同名人员保持独立，`cs_comparison` 仅作为人工核验线索。

### 开放与回退

- 导入后默认可见。如果配置了 `V2_DISCIPLINES` 白名单，须包含 `microelectronics`。两个服务按采集日及同日批次序号倒序读取最近一次完整写入，补录旧日期不会覆盖较新数据。目录缓存最多 60 秒。目录变更后需重新匹配。
- `MICRO_VECTOR_SYNC_ENABLED` 默认关闭。只有获准向供应商发送微电子研究证据与标题后才开启，并核对共享的 `VECTOR_SYNC_ENABLED` 和 `V2_EMBED_DAILY_DOCUMENTS`。开启后首轮可能产生费用。未生成向量时使用结构化评分或关键词降级。仅关闭同步不会撤销已有向量。
- 回退时从学科列表移除该项，关闭微电子向量同步并重建两个服务。保留原有学科、历史批次及用户收藏。修订错误数据时提交完整修订包，使其日期不早于当前批次。完全相同的旧包重导不会切回旧版。若需恢复原数据，先在独立库恢复备份并核对，涉及撤下请求时一并清理对应向量与临时结果。

## 生物（Biology）

生物数据使用独立隔离表，不写入 CS、数学或微电子表。由管理员在目标库执行 `database/bio_schema.sql` 与 `database/bio_roles.sql`，按最小权限分别授予 `jl_bio_import`、`jl_api`（不含 `dossier` 原文列）和 `jl_ai`（仅研究文本、分面与代表作标题）。

### 校验与原子导入

`database/import_bio.py` 支持单目录或多目录合并导入（例如同时传入 MIT/Stanford `coverage.json` 批次与 16 校 `full/manifest.json` 批次），按 `faculty_id` 全局去重并校验分面白名单、已核验招生公告与 `listed_count` 一致性，不入库 `admissions.review` 未核验文本。

```bash
python3 -m database.import_bio /path/to/mit_stanford_batch /path/to/profiles_full_batch
python3 -m database.import_bio /path/to/mit_stanford_batch /path/to/profiles_full_batch --apply --login-path bio
```

第一条仅做离线校验并打印批次计数摘要；第二条在单 InnoDB 事务内原子写入 8 张 `bio_*` 表并在提交后逐表核对行数。重复导入相同内容自动跳过写入并复核。

### 开放与回退

- 生物有效快照默认可见。核验真实采集覆盖率、归属抽检与来源外传授权后，按需设置 `BIO_VECTOR_SYNC_ENABLED=true` 并重建 `ai`。
- 回退时明确设置不含生物的子集，如 `V2_DISCIPLINES=cs,math,microelectronics` 并关闭 `BIO_VECTOR_SYNC_ENABLED`，重建服务即可，历史批次与其他学科不受影响。

## 独立多榜单排名（`rankings_schema.sql` / `rankings_roles.sql`）

支持 U.S. News 研究生院（`usnews_grad`）、CSRankings（`csrankings`）、OpenAlex（`openalex`）、GRAS 软科（`gras`）与 QS 学科（`qs_subject`）五类榜单按学科独立存储与审核发布：
- `ranking_releases`：版本化发布记录（`staged` / `published` / `superseded` / `rejected`）及变更摘要。
- `ranking_entries`：院校名次明细（支持区间与并列名次）。
- `ranking_update_jobs`：由管理员面板触发的手动更新任务队列（`collect` 或 `csv_import`），由 `data-update rankings-poll` 消费并生成待审版本，经人工核对 Diff 后在管理端 TOTP 确认发布。

## 数据治理与运行观测（`governance.sql` / `governance_roles.sql`）

在 `schema.sql`、`mail_admin.sql` 与 `roles.sql` 之后对 `jiaoliu` 执行，支持幂等重复运行以完成枚举列滚动升级：
- `advisor_revisions`：只追加版本化人工修订账本，覆盖 `name`、`title`、`officialProfile`、`portraitUrl`、`directions` 五个字段，记录 `school_key`、`source_version`、`base_value`、`manual_value`、`decision`（`set`/`keep`/`release`）、`evidence_url`、`ticket_id`、`actor` 与 `reason`。`jl_admin` 仅有 `SELECT, INSERT` 权限（不可篡改历史）；`jl_api` 与 `jl_ai` 仅获授公开叠加列（不含 `actor`/`reason`/`evidence_url`/`ticket_id`）。
- `ops_http_windows`：5 分钟 UTC 聚合流量与延迟分桶表（`backend`、`admin`、`ai`），不含请求路径、查询词或客户端地址。
- `ops_collection_events`：四学科采集与入库阶段只追加事件表，由 `jl_import` 及 `jl_{math,micro,bio}_import` 写入脱敏阶段标识，由 `jl_admin` 只读展示于运行看板。
- `campus_domains`（定义于 `mail_admin.sql`）：由 `governance_roles.sql` 授予 `jl_admin` 完整读写权限，供管理端「数据维护 -> 校园域名」经 TOTP 审计维护。

## 学科 SQL 接入契约

所有在 `backend/internal/subjects/subjects.json` 注册的学科均须满足跨服务契约测试（`PYTHONPATH=.. python3 -B -m unittest scripts.test_subjects`）：提供对应 `<prefix>_schema.sql`、`<prefix>_roles.sql`、`<prefix>_admin.sql`，并确保 `jl_api`、`jl_ai`、`jl_<prefix>_import`、`jl_admin` 均按最小权限授予对应快照表及 `ops_collection_events` 权限。
