# 交留后端与 AI 微服务说明

本文档说明交留平台的 **Go/Gin 核心后端（`backend/`）** 与 **Python/FastAPI 内部 AI 微服务（`ai/`）** 的架构职责、接口清单、配置约束、本地研发与运维操作。端到端验收脚本见 [docs/verification.md](docs/verification.md)。

---

## 服务职责与边界

- **`backend/`（Go 1.26 + Gin + GORM + go-redis）**
  - 面向 Nginx 提供同源 REST API（`/api/v1/*`）与健康探针（`/healthz`、`/readyz`）。
  - 负责 MySQL 快照解析、导师检索、榜单排序、论文与会议统计、用户注册/登录/登出/改密/软注销、RBAC 权限校验、Redis 滑窗限流、每日 AI 配额管理及快照级查询缓存。
  - 单向调用内部 `ai/` 服务（携带 `X-Internal-Token`）；当 AI 不可用、未配置、超时或返回错误时自动降级到本地关键词匹配（`snapshot-keywords`）与核验模板草稿（`verified-template`），并退还已预扣的 AI 配额。
- **`ai/`（Python 3.12 + FastAPI + Chroma + PyMySQL）**
  - 仅监听容器内网（`:8000`），所有 `/internal/v1/*` 路由强制校验 `X-Internal-Token`（`hmac.compare_digest` 常量时间比对）。
  - 提供 PII 脱敏、提示词注入防护、进程内自动 Chroma 向量同步（与两阶段语义匹配共享同一线程安全 `ChromaVectorStore` 实例）以及基于真实导师档案和 `docs/frontend/outreach_templates.md` 的套磁信生成。

---

## 核心 API 清单（`/api/v1`）

### 健康与只读检索
| 方法与路径 | 说明 |
| --- | --- |
| `GET /healthz`、`GET /readyz` | 进程存活探针 / MySQL 与 Redis 就绪探针 |
| `GET /api/v1/health` | 业务健康状态与当前最新 `snapshotDate` |
| `GET /api/v1/filters` | 前端筛选字典（院校、学院、专业、领域、地区、年份窗口、`dataset`、`snapshotDate`） |
| `GET /api/v1/snapshots` | 已导入快照列表 |
| `GET /api/v1/schools`、`GET /api/v1/schools/:school_key` | 学校列表与分校详情（含 `coverage`、`programs`、`sources`） |
| `GET /api/v1/advisors`、`GET /api/v1/advisors/:id` | 导师多条件检索与严格白名单详情（支持 `q`、`school`、`major`、`id`、`sort`、`page`、`role_group`、`research_q`、`evidence_kind`、`admission_*`、`venue_code`） |
| `GET /api/v1/rankings` | 学术排名（支持 `field`、`region`、`period=all\|recent`、`sort`、`order`、`page`） |
| `GET /api/v1/publications`、`GET /api/v1/stats/venues` | 论文检索与会议维度统计 |

### 智能匹配与套磁信（SameOrigin + 可选鉴权 + 限流 + 每日 AI 配额）
| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/v1/matches` | 接收 `{direction, summary}`（严格字段白名单，正文上限 16 KiB），返回 `{items, mode}`（`ai-semantic` 或降级 `snapshot-keywords`） |
| `POST /api/v1/drafts` | 接收 `{advisorId, experience, variant}`，返回 `{advisorId, subject, body, mode}`（`ai-template` 或降级 `verified-template`） |

> 响应头包含 `X-Quota-Limit`、`X-Quota-Remaining`、`X-Quota-Reset`；未登录或邮箱未验证的请求按客户端 IP 共享访客每日配额，已验证邮箱的登录用户按个人 `publicId` 与 `ai_quota_tier` 独立计费，每日 `00:00 Asia/Shanghai` 自动重置。

### 账号、JWT 与 RBAC
| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `POST /api/v1/auth/register` | SameOrigin + 限流 | 校验 reCAPTCHA，发送注册确认邮件，仅返回 `{pending:true}` |
| `POST /api/v1/auth/login` | SameOrigin + 限流 | 校验 reCAPTCHA、邮箱与 bcrypt 密码，记录 `last_login_ip` / `last_login_at` |
| `POST /api/v1/auth/logout` | SameOrigin + Bearer | 将当前 JWT `jti` 写入 Redis 黑名单（TTL 对齐令牌剩余有效期） |
| `POST /api/v1/auth/change-password` | SameOrigin + Bearer | 修改密码并递增 `token_version`，旧令牌立即全端失效 |
| `GET /api/v1/users/me` | Bearer | 查询当前登录用户资料 |
| `GET /api/v1/users/me/quota` | 已验证邮箱 + Bearer | 查询当前用户今日 AI 配额详情 |
| `DELETE /api/v1/users/me` | SameOrigin + Bearer | 事务内软删除并改写邮箱释放唯一索引，同时吊销令牌 |
| `GET /api/v1/auth/recaptcha` | 公开 | 返回 `{siteKey}` |
| `POST /api/v1/auth/register/confirm` | SameOrigin + 限流 | 提交 `{token}` 创建已验证账户，随后手动登录 |
| `POST /api/v1/auth/email-verification/confirm` | SameOrigin + 限流 | 提交 `{token}`，验证后按精确域名判断校园认证 |
| `POST /api/v1/users/me/email` | SameOrigin + Bearer | 提交 `{email,currentPassword}`，向新邮箱发送换绑确认邮件 |
| `POST /api/v1/auth/email-change/confirm` | SameOrigin + 原会话 Bearer + 限流 | 提交 `{token}`，换绑并重算学校和配额等级，保留登录 |
| `POST /api/v1/auth/password-reset/request` | SameOrigin + 限流 | 提交 `{email,captcha}`，通过 reCAPTCHA 后统一返回受理 |
| `POST /api/v1/auth/password-reset/confirm` | SameOrigin + 限流 | 提交 `{token,newPassword}`，重置后重新登录 |
| `POST /api/v1/auth/session-reset/request` | SameOrigin + Bearer + 限流 | 向当前账户邮箱发送重置链接，提交 `{}` |
| `POST /api/v1/auth/session-reset/confirm` | SameOrigin + 原会话 Bearer + 限流 | 提交 `{token,newPassword}`，重置并吊销旧会话 |
| `POST /api/v1/feedback` | SameOrigin + Bearer + 已验证邮箱 | 提交 `{category,subject,body,appointment_id?}`，返回工单 ID |
| `GET /api/v1/feedback`、`GET /api/v1/feedback/:id` | Bearer + 已验证邮箱 | 本人最近 50 单及公开会话 |

旧跨账号查询和管理接口已移除。首次部署及旧库升级请先阅读[邮件与独立管理站手册](docs/mail-admin.md)。

### 内部 AI 服务接口（仅容器内网，`X-Internal-Token` 鉴权）
| 方法与路径 | 说明 |
| --- | --- |
| `GET /healthz` | 返回 `embedding_configured` 及最近一次向量同步状态（`vector_sync`） |
| `POST /internal/v1/match` | PII 脱敏 + 向量检索 Top-20 + 可选 LLM 重排 |
| `POST /internal/v1/draft` | 基于 MySQL 真实导师上下文生成模板约束的纯文本套磁信 |
| `POST /internal/v1/sync-vectors` | 手动触发一次线程安全的进程内全量快照向量同步（自动清理已删除导师向量） |

---

## 关键环境变量与生产强校验

完整模板见根目录 [.env.example](../.env.example)。当设置 `APP_ENV=production` 时：

1. **Go 后端（`internal/config/config.go`）** 启动时强制校验以下条件，不满足直接退出：
   - `JWT_SECRET` 不能为空、不能包含默认占位符，且长度 `>= 32`。
   - `MYSQL_DSN` / `MYSQL_PASSWORD`、`REDIS_PASSWORD` 不能为空或占位符。
   - `ALLOWED_HOSTS` 与 `ALLOWED_ORIGINS` 均必须显式配置。
   - 若启用了 `AI_SERVICE_URL`，`INTERNAL_API_TOKEN` 必须为非占位符且长度 `>= 16`。
2. **AI 服务（`ai/app/config.py`）** 启动时强制校验：
   - `INTERNAL_API_TOKEN` 必须为非占位符且长度 `>= 16`。
   - `MYSQL_PASSWORD` 不能为空或占位符。
   - 不会将 `/embeddings` 请求路由至 `*.deepseek.com`；使用 DeepSeek 作为对话模型时，必须额外配置 `EMBEDDING_API_BASE_URL`、`EMBEDDING_API_KEY` 与 `EMBEDDING_MODEL`。
3. **超时协调**：
   - 前端对 `/matches` 和 `/drafts` 的超时为 **30 秒**；Go 默认 `AI_SERVICE_TIMEOUT_SECONDS=20`；AI 外部模型调用默认 `LLM_TIMEOUT_SECONDS=30`。如调整 `AI_SERVICE_TIMEOUT_SECONDS`，建议保持 `<= 25` 秒，确保 Go 优雅降级先于浏览器超时触发。

---

## 本地开发与测试

### 1. 启动本地依赖并采集数据

在仓库根目录配置 `.env` 后执行。独立的 `jiaoliu-dev` 项目复用全栈的 MySQL 建表脚本，默认只启动 MySQL 和 Redis，分别绑定本机 3307 和 6379。新库不导入样本数据。旧版 mock 卷保留，不会自动挂载。

```bash
docker compose -f compose.dev.yaml up -d --wait
docker compose -f compose.dev.yaml run --rm --build data-update run cs
```

单科可替换为 `math`、`microelectronics` 或 `bio`，全部学科用 `run --all`。采集需要联网，已有快照可用 `sync cs` 重试入库。详见[统一采集说明](../data_update/README.md)。固定数据的集成测试使用[独立测试项目](../database/mock/README.md)。

### 2. 运行 Go 后端测试与服务

```bash
cd backend
go vet ./...
go test -race -v ./...
go build ./...

# 本地直接启动（读取 .env）：
go run ./cmd/server
```

### 3. 运行 Python AI 服务与测试

```bash
cd ai

# 离线核心管线测试（不依赖外部网络或容器）：
pytest -o cache_dir=/tmp/ai-pytest-cache -v \
  tests/test_pii_redactor.py \
  tests/test_prompt_guard.py \
  tests/test_pdf_parser.py \
  tests/test_sync_vectors.py \
  tests/test_llm_client.py \
  tests/test_match_pipeline.py \
  tests/test_draft_pipeline.py

# 安装完整依赖后运行全部测试（含 FastAPI TestClient 鉴权与路由测试）：
pip install -r requirements.txt
pytest -o cache_dir=/tmp/ai-pytest-cache -v
```

---

## 运维要点：快照切换与向量同步

- **零停机快照切换**：使用 `database/init_mysql.py` 导入新日期快照后，Go 后端自动解析最新 `snapshot_date`，Redis 查询缓存键带有快照日期前缀（`jiaoliu:cache:<snapshot_date>:...`），无需重启后端或清空 Redis。
- **自动与即时向量同步**：`ai` 容器启动后自动执行首次同步并每 `VECTOR_SYNC_INTERVAL_SECONDS`（默认 300 秒）检查更新；导入新快照后如需立即生效，执行：
  ```bash
  sudo docker compose exec ai python -m worker.sync_vectors --trigger-api
  ```
- **Redis 内存策略**：`compose.yaml` 与 `compose.dev.yaml` 均已配置 `--maxmemory-policy noeviction`，防止内存压力下驱逐 JWT 登出黑名单。
