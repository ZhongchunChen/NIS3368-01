# 交留（Jiaoliu）· 美国 CS 研究生导师检索、智能匹配与套磁平台

**交留（Jiaoliu）** 是面向计算机科学研究生申请者的全栈导师信息平台，整合了美国 Top 30 CS 院校官网导师核验数据、DBLP 论文与 Google Scholar 引用快照、MySQL 8.4 关系存储、Go/Gin 核心 API、Redis 会话与限流配额、Python FastAPI + Chroma 语义匹配/套磁信微服务，以及 Nginx 同源网关与原生前端界面。

---

## 系统架构

```text
浏览器 ──▶ Nginx 同源网关 (127.0.0.1:8080 -> :80，唯一对外入口)
             ├── 静态白名单资源 (frontend/public: /, /app.css, /app.js, /api-client.js, /workspace.js, /assets/*)
             └── /api/v1/* 与 /api/v2/* ──▶ Go/Gin 核心后端 (:8080，容器内网)
                                 ├── MySQL 8.4 (:3306，导师快照、论文、招生公告、用户表)
                                 ├── Redis 7 (:6379，JWT 吊销、滑窗限流、每日 AI 配额、快照缓存)
                                 └── /internal/v1/* 与 /internal/v2/* ──▶ Python FastAPI AI 微服务 (:8000，容器内网)
                                                          ├── Chroma 本地向量库 (/data/chroma，进程内定时同步)
                                                          ├── Chat LLM Provider (套磁信、v1 重排与 v2 推荐理由)
                                                          └── Embedding Provider (语义向量检索)
```

**核心设计原则：**
- **数据可核验**：所有导师、论文、引用和招生公告均来自带日期快照（`snapshot_date`）的结构化数据，缺失指标严格保留 `null`（界面展示「—」），绝不虚构。
- **单向隔离与优雅降级**：仅 Nginx 暴露宿主机端口；MySQL、Redis、Go、AI 与数据更新服务均隔离在 Docker 内网 `jiaoliu_net`。当 AI 服务不可用或外部模型超时时，核心检索/榜单不受影响，`/api/v1/matches` 和 `/api/v1/drafts` 自动降级为本地关键词匹配与核验模板草稿，并自动退还已扣减的每日 AI 配额。
- **最小化与隐私脱敏**：外部模型调用前先执行 PII 脱敏（邮箱、手机号、座机、学号、身份证号等）与提示词注入防护；JWT 吊销使用 Redis `noeviction` 策略与单调递增 `token_version`。

---

## 仓库目录结构

| 目录 / 文件 | 职责 | 文档入口 |
| --- | --- | --- |
| `frontend/` | 原生 HTML/CSS/JS 前端界面、同源 API 适配层（含账号登录/注册/配额弹窗）、本地 Node 联调服务与快照导入器 | [docs/frontend/README.md](docs/frontend/README.md) |
| `backend/` | Go 1.26 / Gin 核心业务 API、JWT/RBAC 鉴权、Redis 限流/配额/缓存、AI 客户端与优雅降级 | [backend/README.md](backend/README.md) |
| `ai/` | Python 3.12 / FastAPI 内部 AI 微服务：PII 脱敏、注入防护、Chroma 进程内向量同步、两阶段语义匹配、套磁信生成 | [backend/README.md](backend/README.md) |
| `database/` | MySQL 8.4 权威建表脚本 `schema.sql`、快照校验导入工具 `init_mysql.py`、本地 Mock 测试数据 | [database/README.md](database/README.md) |
| `nginx/` | Nginx 同源网关配置（`S11` 安全响应头、`S12` 静态资源白名单、防伪造 `X-Forwarded-For`） | [nginx/nginx.conf](nginx/nginx.conf) |
| `data_update/` | 四学科统一采集、校验、入库与调度 | [采集与定时更新](data_update/README.md) |
| `data_update/math_pilot/` | 五校数学项目、导师名录和分研究方向的论文统计，含质检与 MySQL 定时入库 | [数学数据试点](data_update/math_pilot/README.md) |
| `compose.yaml` | 生产/集成全栈 Docker Compose 编排（Nginx + Go + AI + MySQL + Redis） | [backend/docs/verification.md](backend/docs/verification.md) |
| `.env.example` | 环境变量配置模板（包含 Chat 与 Embedding 解耦配置及生产密钥校验说明） | [.env.example](.env.example) |

---

## 快速启动（Docker Compose 全栈）

### 1. 配置环境变量

```bash
cp .env.example .env
```

编辑 `.env`，重点核对以下配置：
- **基础密钥**（`APP_ENV=production` 时启动强校验，拒绝空值或占位符）：
  - `MYSQL_ROOT_PASSWORD`、`MYSQL_PASSWORD`、`REDIS_PASSWORD`
  - `JWT_SECRET`（至少 32 位随机字符）
  - `INTERNAL_API_TOKEN`（至少 16 位随机字符，Go 与 AI 服务共用）
- **访问域名与同源策略**：
  - `NGINX_BIND_ADDR`、`NGINX_PORT`（默认 `127.0.0.1:8080`）
  - `ALLOWED_HOSTS`、`ALLOWED_ORIGINS`（部署到正式域名时必须与访问地址完全一致）
- **AI 模型配置（Chat 与 Embedding 解耦）**：
  - `LLM_API_BASE_URL`、`LLM_API_KEY`、`LLM_CHAT_MODEL`（如 DeepSeek `https://api.deepseek.com/v1` + `deepseek-chat`）
  - `EMBEDDING_API_BASE_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`（**注意**：DeepSeek 不提供 `/embeddings` 接口，必须指向支持 Embeddings 的 OpenAI 兼容服务，如 OpenAI、SiliconFlow 或 DashScope；若主服务商本身同时支持 Chat 与 Embeddings，则 `EMBEDDING_API_*` 可留空自动复用）

### 2. 启动全栈服务

```bash
sudo docker compose config -q
sudo docker compose up -d --build
sudo docker compose ps
```

### 3. 导入导师数据并触发向量索引

- **方式 A：仅在隔离测试库导入 Mock 数据，禁止用于实际运行的数据库**

```bash
sudo docker compose exec -T mysql \
  sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' \
  < database/mock/seed.sql
```

- **方式 B：采集真实院校资料，校验并合并到 MySQL**

```bash
sudo docker compose run --rm data-update run --all
```

首次升级已有数据库请先按[四学科更新说明](data_update/README.md#docker-四学科统一更新)补建学科表。只采集和校验可用 `sudo docker compose run --rm --no-deps data-update collect --all`。默认北京时间 23:59 调度，CS 每日更新，其余三科每七天更新。单独指定 cs、math、microelectronics 或 bio 可只运行对应学科。

- **手动触发共享 Chroma 向量同步**（AI 服务每 `VECTOR_SYNC_INTERVAL_SECONDS=300` 秒也会自动在进程内轮询同步）：

```bash
sudo docker compose exec ai python -m worker.sync_vectors --trigger-api
```

完成后访问 `http://127.0.0.1:8080/`。新版直接读取业务表，用已有 MySQL 数据即可启动。导入成功后，导师目录最多缓存 60 秒，无需准备归档、发布密钥或切换版本。

### 4. 新版导师信息与我的收藏

已有全套服务的本机可运行以下命令重建服务并通过网关对照两个接口的 CS 日期及人数。

```bash
sudo ./scripts/deploy_cs.sh
```

v1、v2 共用后台向量同步。使用外部模型前确认数据授权，按需在 `.env` 设置每日新增文档上限 `V2_EMBED_DAILY_DOCUMENTS`，示例默认 0。向量未就绪时保留浏览、排序和关键词匹配。`V2_MATCHING_ENABLED` 控制个性化匹配和重排。学科接入、同步延迟和旧库兼容见[数据库说明](database/README.md#导师目录与向量同步)。

- **学科展示** 默认从 CS、数学、微电子、生物读取有效快照，前端首次打开和重置时显示所有可用学科。无需填写 `V2_DISCIPLINES`。如需临时限制，可在 `.env` 指定子集（如 `V2_DISCIPLINES=cs,math`），重建 backend 和 ai。学科表缺失、快照为空或校验失败时跳过该科，全部不可用时返回 503。目录缓存 60 秒，导入后刷新页面即可看到新学科。
- **向量同步** `VECTOR_SYNC_ENABLED` 控制定时同步。默认仅 `CS_VECTOR_SYNC_ENABLED=true`，`MATH_VECTOR_SYNC_ENABLED`、`MICRO_VECTOR_SYNC_ENABLED`、`BIO_VECTOR_SYNC_ENABLED` 默认关闭。已显式开放数学向量同步的旧部署，升级时须设置 `MATH_VECTOR_SYNC_ENABLED=true` 才能继续。展示学科不会自动授权新增向量上传。
- **导师信息** 合并检索和学术排序。AI 搜索先按硬条件筛选，最多召回 100 条任职。Go 按研究、招生、活跃度、引用和院校偏好计算分数与覆盖率，模型仅解释初排前五项。已有候选调权和翻页免费。
- **微电子试点** 独立数据表和可选向量同步见[导入与回退](database/README.md#微电子)，方向筛选与评分见[接口说明](docs/frontend/api.md#微电子试点)。
- **我的收藏** 支持分组、跨组勾选、粘贴经历或本地读取 TXT。一次确认最大额度，逐封生成，失败时停止队列。收藏按身份保存在本机，素材和草稿仅在页面内存中保存。
- **运维验收** 参阅[接口与用量](docs/frontend/api.md)、[集成验收](backend/docs/verification.md)、[排序盲评](backend/evaluation/README.md)和[安全检查记录](docs/security_review.md)。
- **后续开发** [系统邮箱与独立管理面板计划](docs/mail_admin_plan.md)涵盖双域部署、管理员权限迁移、邮箱验证和反馈工单。

---

## 本地研发与测试速查

| 模块 | 命令 |
| --- | --- |
| Go 后端单测（竞态检测） | `cd backend && go vet ./... && go test -race ./... && go build ./...` |
| Python AI 离线单测 | Python 3.12 独立环境安装 `ai/requirements.lock` 后执行 `cd ai && ANONYMIZED_TELEMETRY=FALSE python -m pytest -q tests` |
| 前端契约与账号弹窗测试 | `node --test frontend/test.cjs && python3 -B -m unittest discover -s frontend -p "test_*.py"` |
| 前端本地无库联调服务 | `node frontend/server.cjs`（访问 `http://127.0.0.1:4173/`） |
| 导师采集脚本回归测试 | `PYTHONPATH=data_update python3 -B -m unittest discover -s data_update/tests` |

---

## 第一阶段完成范围与后续规划

### 已完成（Phase 1）
- 美国 Top 30 CS 导师采集与核验流程（2026-12-11 实跑验收：30 所院校、3,617 份档案、53,615 篇去重近五年论文、23 项离线回归测试通过，详见 [采集与定时更新](data_update/README.md)）。
- MySQL 8.4 九表 Schema 与事务型快照导入器。
- Go/Gin 全套检索、榜单、论文、统计、智能匹配、套磁信、JWT 注册/登录/登出/改密/软注销、RBAC 与每日 AI 配额接口。
- Python FastAPI AI 微服务（Chat/Embedding 解耦、PII 脱敏、注入防护、进程内自动向量同步与两阶段语义匹配、模板约束套磁信）。
- Nginx 同源安全网关、前端四页工作区与右上角轻量登录/注册/配额弹窗。

### 后续阶段（Phase 2 / 专项验收）
- 课程安全验收专项（OWASP ZAP 扫描、静态代码安全审计、生产 TLS 终端部署）。
- 高校 `.edu` 邮箱自动认证与管理员后台页面（当前后端已提供 `POST /api/v1/admin/users/:public_id/status` 接口，初始管理员及 Tier 2 升级需通过运维/数据库完成）。
- 服务端收藏夹与草稿云端同步（目前仅收藏持久化到浏览器）。
- 简历 PDF 上传解析接口打通（当前 AI 侧已实现内存态 `pdf_parser.py`，按 `SR-01` 最小化要求暂未开放浏览器文件直传）。
- Go 侧 SSE 流式套磁信转发接口 `/api/v1/drafts/stream`（Nginx 配置中已预留注释模板）。

## 公开导师资料更新

使用 `./data_update/refresh-faculty run --fresh` 可在独立目录中执行空库更新。新快照包含独立的 DBLP 账本、合并后的逐篇署名和按来源记录的总引用。建议先检查版本证据、作者归属与字段缺口，再导入数据库。详见[采集、验收与导入说明](data_update/README.md)。

数学试点可单独展示或与 CS 混合检索。参见[数学数据接入](database/README.md#数学试点)和[数学推荐指标](docs/frontend/api.md#数学试点)。
