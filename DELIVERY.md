# 交留（Jiaoliu）项目交付说明书

> 应用源码与配置位于 [src/](src/)，运维及测试脚本位于 [scripts/](scripts/)。从仓库根目录执行 `cd src` 后，再运行下文的开发、测试和部署命令。

本文档面向项目验收、运维交接与后续演进，汇总最终交付的系统架构、信任边界、学科接入规范、数据治理与质量评估体系、科学化推荐评估体系、统一可观测性、CI/CD 质量门禁及生产交付清单。

---

## 1. 交付范围与模块清单

| 领域 | 核心实现位置 | 交付能力 |
| --- | --- | --- |
| 主站前端 | `frontend/public/`、`frontend/server.cjs` | 双导航工作区（导师信息/我的收藏）、灵活自定义筛选器、多学科排名切换、AI 权重调优与免费重排、套磁信起草、reCAPTCHA v2 账户流程、30 天换绑冷却、独立意见反馈与协议页、404 与小屏适配 |
| 核心业务后端 | `backend/cmd/server/`、`backend/internal/{handler,service,discipline,recommendation,repository,middleware}` | 统一 `/api/v2/*` 目录、匹配、重排、草稿与账户/反馈接口；可配置开关 `LEGACY_API_ENABLED` 兼容 `/api/v1/*` 并输出 RFC 8594 弃用与后继头；版本化人工修订自动叠加；四学科双语概念关键词降级（`common.keywords.v2`） |
| 独立管理中心 | `backend/cmd/admin/`、`backend/internal/ops/`、`admin/public/`、`nginx/admin.conf` | VPN 隔离 HTTPS 独立站点、密码 + TOTP + 恢复码登录、6 角色 RBAC、高危操作二次 TOTP 与不可变审计；统一「数据维护」五大子页（数据质量看板、导师修订、修订线索、学科排名、校园域名）与「运行看板」 |
| 邮件与回执服务 | `backend/cmd/mail-worker/`、`backend/internal/mailer/` | AES-256-GCM 版本化密钥环加密发件箱、事务内入队、SMTP/HTTPS 中继、Mailpit 本地隔离捕获、退信/投诉抑制名单、HMAC-SHA256 签名入站回执 Webhook（带 `X-Request-ID` 追踪） |
| 内部 AI 微服务 | `ai/app/`、`ai/worker/` | `X-Internal-Token` 常量时间鉴权、PII 脱敏、提示词注入防护、Chroma 进程内定时与手动向量同步（叠加 `advisor_revisions` 并受 `V2_EMBED_DAILY_DOCUMENTS` 与分学科开关约束）、v2 语义召回与证据约束推荐理由/套磁信 |
| 采集与排名更新 | `data_update/`、`database/` | CS / Math / Microelectronics / Bio 四学科顺序采集、离线校验、单事务入库与定时调度；管理员面板触发的多榜单排名更新队列（CSRankings、OpenAlex、GRAS、USN/QS CSV 审核发布） |
| 推荐科学化评估 | `backend/evaluation/{blind,calibrate}.py` | 双盲随机化人工评测表单、多指标（`ndcg@10`、`ndcg@5`、`mrr@10`、`err@10`、`hit@5`、`precision@5`、`recall@10`、`reasonAccuracy`、`disciplineCoverage`）、Cohen's $\kappa$ 与二次加权 $\kappa$、配对自助法 95% 置信区间、K 折交叉验证单纯形权重标定与自动准入门禁 |
| 可观测与运维 | `backend/internal/telemetry/`、`scripts/{doctor,check_compose,check_repo_hygiene}.py`、`.github/workflows/backend.yml` | 跨服务统一单行 JSON 日志与 `X-Request-ID` 追踪、脱敏 5 分钟流量桶与 24h 可用性 SLO、只读脱敏部署前体检 `doctor.py`、三阶段 CI/CD（Preflight + 受限角色集成与浏览器 E2E + 多镜像 Trivy 扫描） |

**明确不在本期交付（远期规划）**：
- **统一导师身份体系**（跨学科全局人物合并）：按规划暂不实现，当前按「学科 × 任职」隔离并在单学科已知 `personId` 时去重。
- **数据库高可用与灾难恢复演练自动化**：按规划暂缓，生产环境按 [deploy/README.md](src/deploy/README.md#7-升级备份和回退) 采用一致性备份、异地密钥保管与隔离恢复演练。

---

## 2. 架构与安全信任边界

```mermaid
flowchart LR
    User["申请者浏览器"] -->|"HTTPS 443"| PubGW["主站 Nginx 网关"]
    Ops["管理员 (VPN)"] -->|"HTTPS 443 (VPN IP)"| AdmGW["管理站 Nginx 网关"]

    subgraph AppNet["主站内网 (jiaoliu-production)"]
        PubGW -->|"X-Request-ID"| Backend["Go 核心后端 (jl_api)"]
        Backend -->|"X-Internal-Token + X-Request-ID"| AI["Python AI 服务 (jl_ai)"]
        Mail["Mail Worker (jl_mail)"]
        Collector["Data Update (jl_*_import)"]
    end

    subgraph OpsNet["管理独立网络"]
        AdmGW -->|"X-Request-ID"| Admin["Go 管理后端 (jl_admin)"]
        Admin --> SessRedis[("独立会话 Redis 7 TLS")]
    end

    Backend --> MySQL[("MySQL 8.4 TLS\njiaoliu + jl_management")]
    AI --> MySQL
    Mail --> MySQL
    Collector --> MySQL
    Admin --> MySQL

    Backend --> AppRedis[("应用 Redis 7 TLS\nnoeviction")]
    Admin -->|"受限账号 jl_revoke\n仅 %W~jiaoliu:auth:invalidate:*"| AppRedis
```

### MySQL 8.4 最小权限角色矩阵

| 角色 | 典型服务账号 | 核心权限边界 |
| --- | --- | --- |
| `jl_api` | `app_svc` | 只读四学科业务表、排名发布表、`campus_domains` 及 `advisor_revisions` **公开列**（不含 `actor`/`reason`/`evidence_url`/`ticket_id`）；读写用户白名单列、工单、发件箱、`ops_metrics`、`ops_http_windows` |
| `jl_ai` | `ai_svc` | 仅只读四学科向量索引所需字段及 `advisor_revisions` **公开列**；不可读用户表、审计表或原始档案敏感列 |
| `jl_admin` | `admin_svc` | 读写 `jl_management.*`、`campus_domains`、工单、排名任务与发布状态、`ops_http_windows`；对 `advisor_revisions` **仅 `SELECT, INSERT`**（禁止 `UPDATE/DELETE` 篡改历史）；对 `users` 仅允许更新 `status, token_version` |
| `jl_mail` | `mail_svc` | 读写 `mail_outbox`、`mail_suppressions`、`inbound_receipts`、待确认注册与操作令牌；仅只读用户最小发信字段 |
| `jl_import` / `jl_{math,micro,bio}_import` | 各学科导入账号 | 仅写入对应学科快照表并向 `ops_collection_events` 追加脱敏阶段事件 |

---

## 3. 统一学科接入规范（6 层一致契约）

新增或调整任一学科时，必须按以下 6 层清单同步变更并通过自动化契约检查：

1. **单一清单声明**：在 `backend/internal/subjects/subjects.json` 登记 `id`、`name`、`hasCitations`、`hasActivity`、`prefix`、`snapshots`、`vectorDefault`（非 CS 学科强制 `vectorDefault: false`）。
2. **数据库与最小权限**：提供 `database/<prefix>_schema.sql`、`database/<prefix>_roles.sql`、`database/<prefix>_admin.sql`，并在 `database/governance_roles.sql` 授予对应导入角色向 `ops_collection_events` 写入的权限。
3. **Go 后端注册**：在 `backend/internal/discipline/registry.go` 注册目录加载器，在 `backend/internal/recommendation/registry.go` 注册评分策略，在 `backend/internal/ops/{quality,read}.go` 登记历史与概览查询。
4. **AI 与采集适配器**：同步更新 `ai/app/subjects.py`（`ADAPTERS`）、`ai/app/services/faculty_repo.py`（含 `advisor_revisions` 叠加）与 `data_update/subjects.py`（`PREFIXES`）及 `data_update/jobs.py`。
5. **环境与编排模板**：在 `.env.example`、`deploy/app.env.example`、`compose.app.yaml`、`deploy/app.yaml` 中对齐 `V2_DISCIPLINES`、`FACULTY_SCHEDULE_SUBJECTS`、`<PREFIX>_VECTOR_SYNC_ENABLED` 与导入账号变量。
6. **管理端展示与验收**：更新 `admin/public/maintenance.js` 与 `admin/public/admin.js` 学科选项，并运行以下契约门禁：
   ```bash
   (cd backend && go test ./internal/subjects ./internal/ops ./internal/discipline ./internal/recommendation)
   python3 ../scripts/check_compose.py
   PYTHONPATH=.. python3 -B -m unittest scripts.test_subjects scripts.test_doctor
   ```

---

## 4. 数据治理、五维质量评估与异常检测体系

- **人工修复与冲突解决**：管理中心「数据维护」统一整合五个子标签页——**数据质量**、**导师修订**、**修订线索**、**学科排名**、**校园域名**。导师修订支持 `name`、`title`、`officialProfile`、`portraitUrl`、`directions` 五个字段，写操作均要求二次 TOTP、必填原因与 `https://` 依据链接，并基于 `(source_version, source, revision)` 乐观锁防并发覆盖。新快照到达后按字段独立计算三方状态：
  - `active`（上游未变，人工值生效）
  - `conflict`（上游已变且与人工值不同：前台继续以人工值兜底保护，后台高亮冲突供管理员选择 `keep` 更新基线、`set` 合并新值或 `release` 回退上游）
  - `aligned`（上游已修正至与人工值一致，可随时 `release` 清理）
  - `orphan`（任职消失或学校变更：自动停止叠加，绝不虚构任职，支持 `release` 归档）
- **五维数据质量评分（0–100，A/B/C/D 等级）**：
  - **完整性（35%）**：按学科特征加权统计职称、校方主页、研究方向与论文覆盖率，并同时对比「原始采集」与「治理后有效」覆盖率以量化人工治理收益。
  - **时效性（20%）**：按 CS ≤ 3 天、其余三科 ≤ 10 天 SLA 评估，超期平滑扣分。
  - **唯一性（15%）**：统计跨身份共用校方主页（`duplicate_profile`）与同校同名待核（`duplicate_name`）。
  - **一致性（15%）**：统计未解决修订冲突/孤立修订、论文年份越界（`< 1950` 或 `> 次年`）与跨源引用差异 ≥ 10 倍。
  - **连续性（15%）**：对比上期同校任职数，检测骤降（≥ 25% 或整校归零 `roster_loss`）与异常激增（≥ 50% `roster_surge`）。
- **异常检测与闭环**：异常检测中心按 `critical / warning / info` 分级聚合，附带最多 3 条样本任职 ID 与一键「定位排查」按钮直达筛选后的「导师修订」页面；从「修订线索」发起修订时支持原子勾选将关联用户勘误工单标为已解决并自动留存内部备注。

---

## 5. 推荐算法科学化评估与自适应演进

位于 `backend/evaluation/`，完全离线无网络/数据库/PII 依赖：
1. **双盲评测与统计显著性（`blind.py`）**：对候选池 Top-10 并集做去标识随机化打乱，输出分层与全局 `ndcg@10`、`ndcg@5`、`mrr@10`、`err@10`、`hit@5`、`precision@5`、`recall@10`、`reasonAccuracy`、`disciplineCoverage`；支持重复盲标计算 Cohen's $\kappa$ / 二次加权 $\kappa$，并对候选项与基线执行确定性配对自助法（1,000 次重采样）95% 置信区间与双侧精确符号检验。
2. **自适应权重标定与准入门禁（`calibrate.py`）**：内置 PII 防泄漏守卫（拦截邮箱、手机号、IPv4、JWT 与 `sk-` 密钥），1:1 复现 Go `Engine.Score` 缺项重归一化与同人去重规则，通过 K 折交叉验证单纯形网格搜索输出折外（Out-of-Fold）最优预设权重，并按 5 项硬门禁（标注信度 $\kappa$、全局 NDCG@10 提升与 CI 下界、Hit@5 不回退、各分组无超阈值回退、推荐理由忠实度）给出 `promote / hold / reject` 裁决与 Markdown 审计卡片。

---

## 6. 统一可观测性、部署前体检与 CI/CD 验收

- **统一日志与追踪**：`nginx`、`admin-gateway`、`backend`、`admin`、`mail-worker`、`ai`、`data-update` 全部输出单行 JSON 日志（统一 `ts`、`level`、`service`、`msg`、`request_id` 键名），所有日志与聚合表严禁记录用户查询词、邮箱明文、凭证或任意 URL 路径。
- **运行看板**：管理端「运行看板」汇总核心组件心跳、24 小时服务请求/延迟分桶/5xx 错误率与可用性 SLO、MySQL 连接池、四学科向量索引覆盖率、7 天语义/关键词/结构化匹配趋势、邮件队列、手动排名任务、工单积压及采集事件流。
- **部署前体检**：上线与变更前必须执行 `python3 ../scripts/doctor.py --production [--strict]`；容器就绪后执行 `python3 ../scripts/doctor.py [--production] --live` 验证容器健康、Nginx 配置语法、Redis `noeviction`、数据库最小权限与证书有效期。
- **CI/CD 流水线（`.github/workflows/backend.yml`）**：覆盖 `main` / `dev-backend` 与手动触发，包含 `preflight`（仓储合规、Compose 边界、学科契约、Doctor、评估套件、双网关 `nginx -t`）、`integration`（全量 Schema + 最小权限角色、Go 竞态与限制账号集成、AI `pytest`、数据库 6 项测试、前端契约/冒烟与主站+管理端 Playwright 浏览器测试、采集器 184 项测试）与 `scan`（Trivy 代码库漏洞/密钥扫描及全部 6 个生产镜像构建与扫描）。

---

## 7. 交付验收检查清单

- [x] `python3 ../scripts/check_repo_hygiene.py` 通过（无 `.env`、`docs/README.md`、`*.tex` 或私钥进入 Git）
- [x] `python3 ../scripts/check_compose.py` 与 `scripts.test_subjects` / `scripts.test_doctor` 全部通过
- [x] `nginx/nginx.conf` 与 `nginx/admin.conf` 经 `nginx:alpine nginx -t` 实测通过
- [x] Go `gofmt` / `go vet -tags=integration` / `go test -race ./...` / MySQL 与受限角色 `OPS_DISPOSABLE=1` 集成测试及三入口构建全部通过
- [x] 完整双站浏览器端到端联测 `TestAccountAdminBrowser`（[browser_test.go](src/backend/cmd/server/browser_test.go) + [admin/smoke.cjs](src/admin/smoke.cjs)）在隔离回环 MySQL/Redis/Mailpit/Chromium 环境通过（覆盖注册、邮件确认、管理站 TLS 登录、工单认领/内部备注隔离/公开回复及密码重置）
- [x] Python AI（62 项 `pytest`）、Data Update（184 项单测）、Database（21 项集成测试）、Evaluation（18 项单测）全部通过，并完成四学科 5,436 条真实任职关键词回放
- [x] 前端契约（42 项）、本地冒烟及主站/管理中心 Playwright 浏览器测试（13 项）全部通过
- [x] 四学科在线快照已就绪：`doctor.py --live` 报告 `0 errors, 9 warnings`（CS 30 校 3,032 任职、Math 5 校 1,050 任职、Microelectronics 30 校 514 任职、Bio 16 校 840 任职）
- [x] 最终安全复扫与打包通过：`aquasec/trivy:0.65.0` 对 `HEAD=e7ca590` 源码与全部 7 个生产镜像扫描均 0 HIGH/CRITICAL（`--ignore-unfixed`）；`scripts.package_release` 已生成并校验 `dist/jiaoliu-e7ca590bd52be9dfa3a9510a40acc2c560c7864e.tar.gz` 及 `.sha256`
- [ ] **外部前置依赖与上线前人工事项**：
  1. **生物 2 校上游访问限制**：UNC（`HTTP 403`）与 UW（`HTTP 429`）因校方站点访问控制策略未绕过，当前生物库收录其余 16 所通过校（840 名导师）；待校方策略允许后再补齐 18 校全量自动调度入库。
  2. **微电子引用观测补齐**：需由运维在 `.env` 配置有效 `OPENALEX_API_KEY`（及可选 `S2_API_KEY`）后重跑微电子采集，再核对引用覆盖率并开放微电子引用评分项。
  3. **推荐权重人工盲标调权**：评估框架（`blind.py`、`calibrate.py`）已就绪，需收集真实脱敏人工盲评标注后运行 `calibrate.py fit` 与 `gate` 放行。
  4. **生产环境切换**：按 [deploy/README.md](src/deploy/README.md) 完成私网 TLS 证书、生产 `.env` 强密钥与独立数据库账号、按需开启向量日额度，并执行 `doctor.py --production --live --strict` 放行。
