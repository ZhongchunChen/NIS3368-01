# 交留后端、管理服务与 AI 微服务说明

本文档说明交留平台的 **Go/Gin 三入口服务（`backend/`）** 与 **Python/FastAPI 内部 AI 微服务（`ai/`）** 的架构边界、统一 `/api/v2` 接口、管理端 `/ops/v1` 接口、配置强校验与本地研发测试方法。端到端验收见 [docs/verification.md](docs/verification.md)，独立管理站与邮件运维见 [docs/mail-admin.md](docs/mail-admin.md)。

---

## 服务职责与三入口架构

- **`backend/cmd/server`（主站 API，Go 1.26 + Gin + GORM + go-redis）**
  - 面向主站 Nginx 提供同源 REST API（统一主路径 `/api/v2/*`，可选回退 `/api/v1/*`）及存活/就绪探针（`/healthz`、`/readyz`）。
  - 负责四学科快照校验加载（`internal/discipline`）、版本化人工修订自动叠加（`advisor_revisions`）、多学科个性化匹配与免费重排（`internal/recommendation`）、四学科双语概念关键词降级（`common.keywords.v2`）、套磁信起草、reCAPTCHA v2 账户注册/登录/换绑/重置、Redis `noeviction` 吊销与每日 AI 配额管理。
  - 单向调用内部 `ai/` 服务并透传 `X-Request-ID` 与 `X-Internal-Token`；AI 不可用或超时时自动降级并退还已预扣的 AI 配额。
- **`backend/cmd/admin`（独立管理 API）**
  - 仅部署于受控管理网络，提供 `/ops/v1/*` 接口，强制密码 + TOTP 认证、CSRF 校验、独立会话 Redis 与 `jl_admin` 最小权限数据库角色。
  - 承载五维数据质量评估与异常检测（`/ops/v1/quality`）、导师字段修订与三方冲突处理（`/ops/v1/advisors`）、勘误线索（`/ops/v1/corrections`）、学科排名审核发布（`/ops/v1/rankings`）、校园认证域名维护（`/ops/v1/campus`）、运行看板 SLO 与管道监控（`/ops/v1/runtime`）及不可变操作审计（`/ops/v1/audit`）。
- **`backend/cmd/mail-worker`（异步邮件与回执服务）**
  - 使用 `jl_mail` 角色轮询加密发件箱 `mail_outbox`，通过版本化 AES-256-GCM 密钥环解密投递，支持 SMTP / HTTPS 中继、退信抑制及内网 `:8090 POST /receipts` HMAC-SHA256 签名回执 Webhook（带 `X-Request-ID` 追踪）。
- **`ai/`（Python 3.12 + FastAPI + Chroma + PyMySQL）**
  - 仅监听容器内网 `:8000`，所有 `/internal/*` 路由强制 `hmac.compare_digest` 校验 `X-Internal-Token`。
  - 提供 PII 脱敏、提示词注入防护、进程内自动/手动 Chroma 向量同步（使用 `jl_ai` 角色自动叠加 `advisor_revisions` 公开修订列，与 Go 目录保持一致）、`/internal/v2/recall`、`/internal/v2/explain`、`/internal/v2/drafts` 与兼容 `/internal/v1/*` 接口。

---

## 核心 API 清单

### 主站统一接口（`/api/v2`）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /healthz`、`GET /readyz`、`GET /api/v2/health` | 存活探针 / MySQL 与 Redis 就绪探针 / v2 业务健康检查 |
| `GET /api/v2/disciplines` | 四学科目录元数据、`releaseId`、统计年份窗口、分面/方向字典、可用排名来源与评分预设 |
| `GET /api/v2/advisors`、`GET /api/v2/advisors/:appointmentId` | 跨学科/单学科多条件检索与详情（支持 `discipline`、`school`、`field`、生物分面、招生硬条件、`ranking`、`q`、`period`、`sort`、`order`、`page`、`page_size`） |
| `GET /api/v2/usage` | 查询当前主体（登录账号或访客 IP）今日 AI 配额状态，不扣减配额，并为访客下发 `jl_guest` Cookie |
| `POST /api/v2/matches` | 多学科个性化匹配（支持 `Idempotency-Key` 幂等重放、硬条件与软偏好分离、语义召回或四学科双语关键词降级及结构化评分） |
| `POST /api/v2/matches/reorder` | 固定候选池内免费调整权重与翻页（15 分钟会话有效，切换模式或目录更新返回 409，过期返回 410） |
| `POST /api/v2/drafts` | 统一套磁信接口：默认免费生成核验模板；传 `useAI: true`（当前支持 CS 任职）时经同一配额与退还链路调用 `/internal/v2/drafts` |
| `GET /api/v2/auth/recaptcha`、`POST /api/v2/auth/{register,register/confirm,login,logout,change-password,password-reset/request,password-reset/confirm,email-verification/confirm,email-change/confirm,session-reset/request,session-reset/confirm}` | 完整账户认证与邮箱确认流程（详见 [主站路由](cmd/server/router.go)） |
| `GET/DELETE /api/v2/users/me`、`GET /api/v2/users/me/quota`、`POST /api/v2/users/me/{email,nickname}` | 个人资料、配额查询、昵称修改、30 天冷却邮箱换绑与事务软注销 |
| `POST/GET /api/v2/feedback`、`GET /api/v2/feedback/:id` | 已验证用户意见反馈与导师数据勘误提交及会话查询 |

> **旧版 `/api/v1` 兼容策略**：通过环境变量 `LEGACY_API_ENABLED` 控制（本地默认 `true`，生产模板默认 `false`）。开启时 `/api/v1/*` 共享同一认证与限流链并自动返回 `Deprecation: true` 及 `Link: </api/v2/...>; rel="successor-version"` 响应头；关闭后统一返回 404。

### 管理后端接口（`/ops/v1`，独立部署）

| 路径 | 角色权限 | 说明 |
| --- | --- | --- |
| `GET/POST/DELETE /ops/v1/session` | 公开登录 / 已认证 | 密码 + TOTP/恢复码登录、会话续期与退出 |
| `GET /ops/v1/overview` | `support` / `accounts` / `ops` / `data` / `owner` | 概览指标、反馈进度、两期快照对比、服务心跳与校园域名统计 |
| `GET /ops/v1/runtime` | `ops` / `owner` | 24h 服务流量与可用性 SLO、延迟分桶、MySQL 连接池、分学科向量覆盖率、7 天匹配与降级、邮件/排名/工单队列及采集事件流 |
| `GET /ops/v1/quality` | `data` / `owner` | 五维数据质量评分（原始 vs 治理后对比）、修订状态汇总、分级异常检测中心（含样本 ID）与逐校覆盖率 |
| `GET/POST /ops/v1/advisors` | `data` / `owner` | 按学科/学校/治理状态/缺失字段检索导师、查看原始基线与修订历史、TOTP 保护提交 `set`/`keep`/`release` 修订并可选同步关闭关联勘误工单 |
| `GET /ops/v1/corrections` | `data` / `owner` | 按状态筛选带修订计数的导师勘误工单线索 |
| `GET/POST /ops/v1/rankings` | `ops` / `data` / `owner` | 查看排名版本与任务队列，TOTP 保护触发更新、发布或驳回待审榜单 |
| `GET/POST /ops/v1/campus` | `ops` / `data` / `owner` | 检索并经 TOTP 审计维护高校认证邮箱域名白名单 `campus_domains` |
| `POST /ops/v1/users`、`POST /ops/v1/status` | `support`(查) / `accounts` / `owner` | 精确查找用户、封禁/解封并同步吊销 Redis |
| `POST /ops/v1/user-directory` | `owner` | 浏览未注销用户、分页筛选、查看脱敏详情和当日 AI 用量。列表与详情查询写入审计，检索词不进入 URL |
| `GET/POST /ops/v1/tickets` | `support` / `owner` | 反馈工单认领、分类、内部备注、公开邮件回复、标记待修订及待核入站邮件归档 |
| `GET/POST /ops/v1/mail-jobs`、`suppressions` | `ops` / `owner` | 邮件发件箱查看与提前重试、移出邮箱黑名单 |
| `GET /ops/v1/audit` | `audit` / `owner` | 多维审计检索 |
| `GET/POST /ops/v1/accounts` | `owner` | 查看、新增、调整角色及停用管理员，写操作要求新的动态口令与操作原因 |

#### 新增管理员

系统所有者从「用户管理 → 管理员列表 → 新增管理员」填写账号、角色、12–72 字节密码、操作原因和本人新的动态口令。成功后仅显示一次设置密钥与 8 枚单次恢复码。新管理员在 Google Authenticator 中选择「输入设置密钥」，类型选择「基于时间」，并单独离线保管恢复码。首次开通与丢失密钥后的恢复见[管理身份、会话与恢复](docs/mail-admin.md)。

#### 升级用户管理

- 既有数据库由迁移账号执行 `GRANT SELECT(nickname) ON jiaoliu.users TO 'jl_admin';` 后即可查看和搜索昵称。未授权时列表保留其他字段和筛选条件。新库的 `database/roles.sql` 已包含该权限。
- 当日用量为可选项。管理站的 `ADMIN_QUOTA_REDIS_URL` 需指向主站同一 Redis 库，使用独立账号，权限限于 `+get +ping %R~jiaoliu:quota:ai:*`。本地 Compose 可通过主站的 `QUOTA_READER_PASSWORD` 创建 `jl_quota_read`。管理站的 `AI_QUOTA_TIER1_DAILY`、`AI_QUOTA_TIER2_DAILY` 须与主站一致。若未配置只读连接或查询失败，详情仍展示配额等级，用量显示“暂不可用”。

---

## 统一日志、追踪与配置强校验

- **统一结构化日志**：`backend`（Zap）、`admin` / `mail-worker`（`telemetry.ConfigureLogs` + `slog`）、`ai`（`app/logging_utils.py` + `ContextVar`）、`data-update` 与双 Nginx 网关均输出单行 JSON（统一 `ts`、`level`、`service`、`msg`、`request_id` 键），严禁输出查询词、密钥、邮箱明文或任意 URL 路径。
- **生产强校验（`APP_ENV=production`）**：启动时校验强随机 `JWT_SECRET`（≥32）、`INTERNAL_API_TOKEN`（≥16）、非占位数据库/Redis 密码、MySQL `tls=true`、Redis TLS、`APP_PUBLIC_ORIGIN` 精确 HTTPS 来源、单 IP `TRUSTED_PROXIES` 及已注册学科白名单 `V2_DISCIPLINES`。
- **超时层级约束**：浏览器超时 30s > Go `AI_SERVICE_TIMEOUT_SECONDS`（建议 ≤ 25s）> AI `LLM_TIMEOUT_SECONDS`（默认 7s），确保优雅降级早于浏览器超时完成；`scripts/doctor.py` 会自动校验该约束。

---

## 本地研发与测试

```bash
# 1. 启动本地依赖（MySQL 3307 + Redis 6379）
docker compose -f compose.dev.yaml up -d --wait

# 2. Go 格式化、静态检查、竞态单测与三入口编译
cd backend
test -z "$(gofmt -l cmd internal pkg)"
go vet ./...
go test -race ./...
go build ./cmd/server ./cmd/admin ./cmd/mail-worker

# 3. Python AI 全量单测（含修订叠加与结构化日志）
cd ../ai
ANONYMIZED_TELEMETRY=FALSE pytest -q tests

# 4. 跨服务学科契约与部署体检单测
cd ..
python3 ../scripts/check_repo_hygiene.py
python3 ../scripts/check_compose.py
PYTHONPATH=.. python3 -B -m unittest scripts.test_subjects scripts.test_doctor backend.evaluation.test_blind backend.evaluation.test_calibrate
```
