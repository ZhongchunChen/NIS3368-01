# 交留（Jiaoliu）· 多学科研究生导师检索、智能匹配、套磁与数据治理平台

> 应用源码与配置位于 [src/](src/)，运维及测试脚本位于 [scripts/](scripts/)。从仓库根目录执行 `cd src` 后，再运行下文的开发、测试和部署命令。

**交留（Jiaoliu）** 是面向计算机科学（CS）、数学（Math）、微电子（Microelectronics / EE）与生物学（Biology）研究生申请者的全栈导师检索与智能匹配平台。系统集成了多学科官方名录与多源论文/引用快照采集、MySQL 8.4 最小权限关系存储、Go/Gin 统一 `/api/v2` 核心业务 API、独立部署的管理与数据治理中心（`admin` + HTTPS `gateway`）、异步加密邮件服务（`mail-worker`）、Redis 7 会话/吊销/配额/限流存储，以及 Python FastAPI + Chroma 内部语义匹配与套磁信微服务。

> [结项材料与答辩演示](docs/结项材料.md)

> 项目完整交付架构、信任边界、学科接入规范与运维验收清单见 [DELIVERY.md](DELIVERY.md)。

---

## 系统架构

```text
申请者浏览器 ──▶ 主站 Nginx 网关 (127.0.0.1:8080 / 生产 443)
                   ├── 静态白名单资源 (frontend/public: /, /app.*, /workspace.js, /api-client.js, /assets/*)
                   └── /api/v2/*（及可选兼容 /api/v1/*）──▶ Go/Gin 核心后端 (:8080，内网)
                                                               ├── MySQL 8.4 (jl_api 角色：四学科快照、排名、修订叠加、用户、工单、发件箱)
                                                               ├── Redis 7 (noeviction：JWT 吊销、滑窗限流、每日 AI 配额、目录/结果缓存)
                                                               └── /internal/v1/* & /internal/v2/* ──▶ Python FastAPI AI 微服务 (:8000，内网)
                                                                                                         ├── Chroma 本地向量库 (jl_ai 角色 + 修订叠加)
                                                                                                         ├── Chat LLM Provider (套磁信、v2 推荐理由)
                                                                                                         └── Embedding Provider (分学科显式授权向量检索)

运维/数据管理员 (VPN) ──▶ 管理站 HTTPS 网关 (127.0.0.1:8081 / 生产 VPN 443)
                            └── /ops/v1/* ──▶ Go 管理后端 (cmd/admin，TOTP + 独立会话 Redis + 受限 jl_revoke 吊销账号 + jl_admin 角色)

异步与采集服务（均无公网入站端口）：
  ├── mail-worker (cmd/mail-worker，jl_mail 角色，AES-GCM 密钥环解密发件箱，支持 SMTP / HTTPS 中继与签名回执 Webhook)
  └── data-update (四学科顺序采集/校验/入库调度 + 管理员手动驱动的多榜单排名更新 Worker)
```

**核心工程与安全特性：**
- **四学科统一契约**：以 `backend/internal/subjects/subjects.json` 为单一事实源，跨 Go 目录加载器、推荐策略注册表、AI 向量适配器、采集器、数据库建表/最小权限脚本、Compose 模板与管理端 UI 执行一致性校验。
- **数据治理与质量评估**：采用只追加、版本化 `advisor_revisions` 账本，支持 `name`、`title`、`officialProfile`、`portraitUrl`、`directions` 五类字段人工修订、上游变更三方冲突检测（`active` / `conflict` / `aligned` / `orphan`）、AI 向量同步叠加、校园认证域名治理（`campus_domains`）、五维数据质量评分看板（完整性/时效性/唯一性/一致性/连续性）与分级异常检测定位。
- **统一可观测性与部署前检查**：全链路统一单行 JSON 结构化日志与 `X-Request-ID` 传播（Nginx、Go `backend`/`admin`/`mail-worker`、Python `ai`/`data-update`），后台聚合脱敏窗口 SLO 与运行看板，配合只读脱敏检查工具 `scripts/doctor.py`。
- **科学化推荐评估与优雅降级**：提供离线盲评、Cohen's $\kappa$ / 配对自助法显著性检验、与 Go 引擎同口径的交叉验证自适应权重标定及准入门禁（`backend/evaluation/`）；AI 不可用时自动降级为四学科双语概念关键词匹配（`common.keywords.v2`）与核验模板草稿并退还 AI 配额。

---

## 仓库目录结构

| 目录 / 文件 | 职责 | 文档入口 |
| --- | --- | --- |
| `src/frontend/` | 原生 HTML/CSS/JS 主站前端、`/api/v2` 适配层、本地联调服务与契约/浏览器测试 | [系统设计说明书](docs/系统设计说明书.md) |
| `src/admin/` | 独立管理中心前端（运行看板、数据维护五子页、工单与审计）及 Playwright 契约测试 | [backend/docs/mail-admin.md](src/backend/docs/mail-admin.md) |
| `src/backend/` | Go 1.26 三入口服务：`cmd/server`（主站）、`cmd/admin`（管理）、`cmd/mail-worker`（邮件） | [backend/README.md](src/backend/README.md) |
| `src/backend/evaluation/` | 离线盲评、统计显著性、自适应权重标定与准入门禁工具 | [backend/evaluation/README.md](src/backend/evaluation/README.md) |
| `src/ai/` | Python 3.12 / FastAPI 内部 AI 微服务：PII 脱敏、注入防护、Chroma 同步（含修订叠加）、语义召回与套磁信 | [backend/README.md](src/backend/README.md) |
| `src/database/` | MySQL 8.4 四学科 Schema、排名表、邮件/管理表、数据治理表与最小权限角色脚本 | [database/README.md](src/database/README.md) |
| `src/data_update/` | 四学科统一采集、校验、入库、定时调度与多榜单排名更新 Worker | [data_update/README.md](src/data_update/README.md) |
| `src/nginx/` | 主站与管理站 Nginx 网关配置（`S11` 安全头、`S12` 静态白名单、脱敏 JSON 日志） | [nginx/nginx.conf](src/nginx/nginx.conf) |
| `src/deploy/` | 生产独立部署叠加配置、HTTPS 模板、最小权限初始化与上线操作手册 | [deploy/README.md](src/deploy/README.md) |
| `scripts/` | 部署前只读体检 `doctor.py`、Compose 边界校验 `check_compose.py`、学科契约与仓储合规检查 | [DELIVERY.md](DELIVERY.md) |

---

## 快速启动（本地全栈）

### 1. 准备配置与证书

```bash
install -m 600 .env.example .env
install -m 600 .env.mail.example .env.mail
install -m 600 .env.admin.example .env.admin
```

按 [backend/docs/mail-admin.md](src/backend/docs/mail-admin.md) 填写数据库与 Redis 密码、`JWT_SECRET`、`INTERNAL_API_TOKEN`、`MAIL_KEYS`、`ADMIN_KEY`、`RECAPTCHA_SITE_KEY`/`RECAPTCHA_SECRET_KEY`，并在 `certs/admin/` 准备本地 `ops.localhost` 证书。

### 2. 部署前配置体检与启动

```bash
# 脱敏只读配置体检（不泄露密钥）
python3 ../scripts/doctor.py

# 启动主站全栈（含 MySQL、Redis、Backend、AI、Nginx、Mail-Worker、Mailpit）
docker compose --env-file .env --env-file .env.mail \
  -f compose.yaml -f compose.mail.yaml --profile capture up -d --build

# 初始化本地管理数据库账号并启动独立管理站
python3 ../scripts/check_admin_db.py --create
docker compose --env-file .env.admin \
  -f compose.admin.yaml -f compose.admin.local.yaml up -d --build

# 运行实时只读探活与权限核对
python3 ../scripts/doctor.py --live
```

### 3. 采集导师数据与按需向量同步

```bash
# 采集、校验并入库全部四学科（可替换为 cs / math / microelectronics / bio）
docker compose run --rm data-update run --all

# 手动触发 AI 向量同步（默认仅 CS 开启向量上传，其余学科需显式授权 *_VECTOR_SYNC_ENABLED=true）
docker compose exec ai python -m worker.sync_vectors --trigger-api
```

完成后访问主站 `http://localhost:8080`、管理中心 `https://ops.localhost:8081` 与 Mailpit `http://127.0.0.1:8025`。

---

## 研发测试与 CI 验收速查

| 检查项 | 命令 |
| --- | --- |
| 仓储合规、Compose 边界、学科契约、Doctor 与评估套件 | `python3 ../scripts/check_repo_hygiene.py && python3 ../scripts/check_compose.py && PYTHONPATH=.. python3 -B -m unittest scripts.test_subjects scripts.test_doctor backend.evaluation.test_blind backend.evaluation.test_calibrate` |
| Go 格式化、静态检查、竞态单测与三入口构建 | `cd backend && test -z "$(gofmt -l cmd internal pkg)" && go vet ./... && go test -race ./... && go build ./cmd/server ./cmd/admin ./cmd/mail-worker` |
| Python AI 离线测试（含修订叠加与结构化日志） | `cd ai && ANONYMIZED_TELEMETRY=FALSE pytest -q tests` |
| 前端契约、冒烟与管理/主站 Playwright 浏览器测试 | `node frontend/test.cjs && node frontend/smoke.cjs && NODE_PATH=... CHROME_BIN=... node --test frontend/preferences.test.cjs admin/maintenance.test.cjs` |
| 采集脚本与数据库集成回归测试 | `PYTHONPATH=data_update python3 -B -m unittest discover -s data_update/tests` |

生产环境从空库上线、最小权限初始化、灰度切换与回退操作请严格遵循 [deploy/README.md](src/deploy/README.md) 与 [backend/docs/verification.md](src/backend/docs/verification.md)。
