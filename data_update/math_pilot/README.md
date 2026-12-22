# 交留数学项目数据

试点覆盖 MIT、Princeton、UC Berkeley、Brown 和 University of Washington Seattle。`sources.json` 维护各校的纯数学、应用与计算数学项目和官方来源。项目级信息按学位、项目和申请季保存。MIT 纯数与应用的招生入口共享，Princeton PACM、Brown Applied Mathematics 和 UW 的各学位使用各自的项目资料。

## 数据与口径

- 招生数据包含申请截止、优先轮次、时区、考试、申请材料、先修背景、资格考试、导师选择、费用和资助证据。缺明确年份时保留月日。资助保证年限与支持上限分别记录。
- 导师库保留核心、联聘、荣休及其他名录角色，记录研究方向与来源。指导资格和当季招生意向由项目或导师确认，采集到的名录记录默认标为待核实。
- 论文取最近七个完整自然年。按 DOI 或 OpenAlex 作品 ID 去重，利用作者姓名、论文署名机构和唯一作者 ID 匹配当前名录的核心教职。论文得分以完整作者人数和论文署名机构数分摊。
- `taxonomy` 区分 OpenAlex 子领域和 Annals 期刊原页核验的 MSC。质检报告列出各学校的查询覆盖，快照保留每年明细。`openalex_query_complete` 表示采集命中数达到该 OpenAlex 查询返回的总量，`openalex_sample` 和 `msc_sample` 表示样本统计。 [OpenAlex 作品字段](https://help.openalex.org/data/works/attributes/)
- 部分自动请求不可达的招生事实使用带查阅日期的人工核验记录。定时任务优先使用可读的官方网页，核验记录在查阅后 180 天内有效。

## 本地运行

下列命令在仓库根目录运行。依赖使用 `data_update/requirements.txt`。每轮在 `math_data/snapshots/<快照号>/` 写入 `snapshot.json`、质检报告 `quality.md` 和方向统计 `rankings.csv`。快照 JSON 可独立核验和重导入。

```powershell
python -m data_update.math_pilot collect --publication-pages 4
$snapshot = 'math_data/snapshots/填入采集输出的快照号/snapshot.json'
python -m data_update.math_pilot verify --snapshot $snapshot
python -m data_update.math_pilot init-schema --database jiaoliu --user root --password
python -m data_update.math_pilot sync --database jiaoliu --user root --password --snapshot $snapshot
```

`run` 串接采集、验证和入库。`--cache-dir` 可指定本机 HTTP 缓存，`--cache-only` 用已缓存响应重现。可设置 `OPENALEX_API_KEY` 来使用帐号配额。`MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_DATABASE`、`MYSQL_USER` 和 `MYSQL_PASSWORD` 可由运行环境传入。 [OpenAlex API 认证](https://help.openalex.org/api/authentication/)

## MySQL 与定时任务

`database/math_schema.sql` 为已初始化的 `jiaoliu` 库新增 `math_*` 表。每轮导入按完整快照的 SHA-256 识别内容，写表和推进 `math_current_snapshot` 在同一个事务内完成。失败后读请求继续访问当前已发布快照。

Compose 服务按七天间隔运行，保存上次成功时间和待入库快照。数据库暂时不可用时重试待入库版本。

```sh
docker compose -f compose.yaml -f compose.math.yaml --profile math run --rm math-data-update init-schema
docker compose -f compose.yaml -f compose.math.yaml --profile math run --rm math-data-update run --output /workspace/faculty_data
docker compose -f compose.yaml -f compose.math.yaml --profile math up -d math-data-update
```

## 后端查询入口

项目、导师和榜单查询从同一个快照号读取。`facts.deadlines` 含项目申请季与截止日，`facts.funding` 含公开资助口径的结构化记录，`facts.evidence` 带细项来源。

```sql
SELECT p.program_key, p.school_name, p.program_name, p.degree, p.delivery,
       p.facts->'$.deadlines' AS deadlines, p.facts->'$.funding' AS funding
FROM math_current_snapshot AS s
JOIN math_programs AS p ON p.snapshot_id = s.snapshot_id
WHERE s.dataset = 'math' AND p.track = 'applied'
ORDER BY p.school_name, p.program_key;

SELECT r.school_key, r.taxonomy, r.topic_name, r.fractional_score,
       r.paper_count, r.matched_faculty, r.input_scope
FROM math_current_snapshot AS s
JOIN math_rankings AS r ON r.snapshot_id = s.snapshot_id
WHERE s.dataset = 'math' AND r.taxonomy = 'OpenAlex-subfield'
ORDER BY r.topic_code, r.fractional_score DESC, r.school_key;
```
