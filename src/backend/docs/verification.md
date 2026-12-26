# Jiaoliu Backend & Full-Stack Verification Runbook

This runbook verifies the full Jiaoliu stack (`nginx` -> `backend` -> `mysql` + `redis` + `ai`) against the frontend interaction contract (`frontend/public/api-client.js`), security requirements (`docs/需求规格说明书.md`), outreach template rules (`ai/app/services/outreach_prompts.py`), and database contract (`database/schema.sql`).

## 1. Automated Unit & Integration Test Suites

### Go Backend (Unit + Race Detector)
```bash
cd backend
go vet ./...
go test -race -v ./...
go build ./...
```

### Go Backend (Live MySQL + Redis Integration)
Use the [isolated fixture instructions](../../database/mock/README.md) for the fixed snapshot assertions. The normal development database starts empty and uses the crawler.

### Python AI Microservice
```bash
cd ai
# Offline pipeline, PII redaction, prompt guard, PDF parser, and sync tests:
pytest -o cache_dir=/tmp/ai-pytest-cache -v \
  tests/test_pii_redactor.py \
  tests/test_prompt_guard.py \
  tests/test_pdf_parser.py \
  tests/test_sync_vectors.py \
  tests/test_llm_client.py \
  tests/test_match_pipeline.py \
  tests/test_draft_pipeline.py

# Full suite including FastAPI TestClient (requires `pip install -r requirements.txt`):
pytest -o cache_dir=/tmp/ai-pytest-cache -v
```

### Frontend Contract Suite
```bash
node --test frontend/test.cjs
```

---

## 2. Full Stack Boot & Data Initialization (`compose.yaml`)

Only Nginx exposes a host port (`127.0.0.1:8080 -> 80`); `backend`, `ai`, `mysql`, and `redis` stay isolated on `jiaoliu_net`.

```bash
cp .env.example .env
# Edit .env to set strong JWT_SECRET, INTERNAL_API_TOKEN, MYSQL_PASSWORD, REDIS_PASSWORD, and LLM_API_KEY.

# Validate compose & nginx configs:
sudo docker compose config -q
sudo docker run --rm --add-host backend:127.0.0.1 \
  -v "$PWD/nginx/nginx.conf:/etc/nginx/nginx.conf:ro" \
  nginx:alpine nginx -t

# Start full stack:
sudo docker compose up -d --build
sudo docker compose ps
```

### Load fixed samples only in a fresh, disposable smoke-test stack

The requests below assume the fixture advisor IDs. For a regular development stack use `docker compose run --rm data-update run cs` and substitute the collected IDs. Never load these fixtures into an existing application database.

```bash
sudo docker compose exec -T mysql \
  sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' \
  < database/mock/seed.sql
```

### Vector Synchronization (Automatic + On-Demand After Snapshot Import)
The `ai` service runs an **in-process background vector sync scheduler** automatically on startup and every `VECTOR_SYNC_INTERVAL_SECONDS` (default `300s`) sharing the live `ChromaVectorStore` instance. Whenever a new snapshot is imported into MySQL (e.g., via `database/init_mysql.py`), the scheduler picks it up automatically with zero SQLite lock contention.

To trigger an **immediate** sync right after loading a snapshot (without waiting for the next polling interval):
```bash
sudo docker compose exec ai python -m worker.sync_vectors --trigger-api
```
You can also verify sync status via the internal AI health endpoint:
```bash
sudo docker compose exec ai python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/healthz').read().decode())"
```
Confirm `"embedding_configured": true` and `"last_snapshot_date"` matches the latest MySQL snapshot. Once synced, `POST /api/v1/matches` returns `"mode": "ai-semantic"`.

---

## 3. End-to-End Smoke Verification via Nginx (`http://127.0.0.1:8080`)

Set `BASE=http://127.0.0.1:8080`.

### 3.1 Static Allowlist & Security Headers (`S11`, `S12`)
```bash
# Allowed static entry returns 200 with CSP, nosniff, DENY, no-store:
curl -sSI "$BASE/" | grep -iE 'HTTP/|Content-Security-Policy|X-Content-Type-Options|X-Frame-Options|Referrer-Policy|Cache-Control'

# Disallowed files and internal paths MUST return 404:
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/server.cjs")" = "404"
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/internal/v1/ping")" = "404"
```

### 3.2 Core Read Endpoints (`F01–F18`, `S01`, `S08`, `S09`)
```bash
curl -sS "$BASE/api/v1/health"
curl -sS "$BASE/api/v1/filters"
curl -sS "$BASE/api/v1/snapshots"
curl -sS "$BASE/api/v1/schools?sort=rank"
curl -sS "$BASE/api/v1/advisors?q=NLP&sort=publications"
curl -sS "$BASE/api/v1/advisors/stanford-alice-chen"
curl -sS "$BASE/api/v1/rankings?period=all&sort=rank"
curl -sS "$BASE/api/v1/publications?venue=ACL"
curl -sS "$BASE/api/v1/stats/venues"

# S01 Host allowlist rejection (expect 403):
test "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: evil.example' "$BASE/api/v1/health")" = "403"

# S08 Unknown query parameter & invalid sort rejection (expect 400):
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/filters?unexpected=1")" = "400"
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/advisors?sort=invalid")" = "400"
```

### 3.3 Matching, Drafts, Input Controls & Quotas (`F19–F22`, `S02–S07`, `S10`, `I02`)
```bash
# S02 Cross-origin POST rejected with 403:
test "$(curl -s -o /dev/null -w '%{http_code}' -X POST \
  -H 'Origin: https://evil.example' -H 'Content-Type: application/json' \
  -d '{"direction":"NLP"}' "$BASE/api/v1/matches")" = "403"

# S04 Non-JSON Content-Type rejected with 415:
test "$(curl -s -o /dev/null -w '%{http_code}' -X POST \
  -H "Origin: $BASE" -H 'Content-Type: text/plain' \
  -d 'direction=NLP' "$BASE/api/v1/matches")" = "415"

# S05 Extra field rejected with 400 (never echoed back):
curl -sS -i -X POST \
  -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d '{"direction":"NLP","contact":"secret@example.com"}' "$BASE/api/v1/matches"

# Valid same-origin match & draft (I02 literal plain-text preservation):
curl -sS -X POST \
  -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d '{"direction":"natural language processing"}' "$BASE/api/v1/matches"

curl -sS -X POST \
  -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d '{"advisorId":"stanford-alice-chen","experience":"I compared A < B & C > D.","variant":1}' \
  "$BASE/api/v1/drafts"
```

### 3.4 Auth, RBAC, Monotonic Revocation & Daily AI Quota
```bash
# Register -> GET /users/me -> GET /users/me/quota -> change-password -> old token rejected (401)
EMAIL="smoke.$(date +%s)@example.com"
TOKEN=$(curl -sS -X POST -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"SmokePass123!\",\"nickname\":\"Smoke\"}" \
  "$BASE/api/v1/auth/register" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['accessToken'])")

curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/users/me"
curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/users/me/quota"

# Logout immediately revokes the token:
curl -sS -X POST -H "Origin: $BASE" -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/auth/logout"
test "$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/users/me")" = "401"
```

### 3.5 AI Outage Isolation & Graceful Fallback
```bash
sudo docker compose stop ai

# Core read endpoints and /healthz remain 200 OK:
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/health")" = "200"
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/advisors")" = "200"
test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/v1/rankings")" = "200"

# /matches and /drafts degrade gracefully to snapshot-keywords / verified-template (and refund AI quota):
curl -sS -X POST -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d '{"direction":"natural language processing"}' "$BASE/api/v1/matches"
curl -sS -X POST -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d '{"advisorId":"stanford-alice-chen","experience":"NLP systems","variant":1}' "$BASE/api/v1/drafts"

sudo docker compose start ai
```

### 3.6 Snapshot Switching & Cache Invalidation
When a newer `snapshot_date` row is inserted into `faculty_snapshots` (e.g., via `database/init_mysql.py`), `/api/v1/health` reports the new `snapshotDate` and snapshot-scoped Redis cache keys (`jiaoliu:cache:<snapshot_date>:...`) switch immediately without requiring a Redis flush or backend restart.

---

## 4. v2 Snapshot Directory and Personalized Matching

### 4.1 Read from MySQL
Use the regular CS import and database roles. For a local CS stack run `sudo ../scripts/deploy_cs.sh` from the repository root. Verify identical snapshot dates and counts across both directory endpoints. Check that keyword fallback is available while background vector sync catches up. No activation command or release tables are required.

### 4.2 Automated v2 Unit, Redis, MySQL & Recall Diagnostics
```bash
# Go format, race tests (with disposable Redis socket for sliding-window & private reorder tests), and MySQL integration:
redis-server --port 0 --unixsocket /tmp/jl-test.sock --daemonize yes --save ""
(cd backend && test -z "$(gofmt -l cmd internal pkg)" && go vet ./... && \
  JL_TEST_REDIS_SOCKET=/tmp/jl-test.sock go test -race ./... && \
  TEST_MYSQL_DSN="$TEST_MYSQL_DSN" go test -tags=integration -race ./internal/repository -run MySQLIntegration && \
  go build ./...)

# Offline recall sensitivity (k=50/100/200/mixed100) and opt-in 300k synthetic load test:
(cd backend && go test -v ./internal/handler -run TestRecallSensitivity)
(cd backend && JL_LOAD_DURATION=10s JL_TEST_REDIS_SOCKET=/tmp/jl-test.sock go test -v ./internal/handler -run TestCatalogLoad)

# Locked Python AI tests (including persisted Chroma retrieval & evidence checks) and DB release tests:
(cd ai && ANONYMIZED_TELEMETRY=FALSE python -m pytest -q tests)
MYSQL_TEST_COMMAND="$MYSQL_TEST_COMMAND" python3 -B -m unittest database.test_snapshot_merge database.test_releases

# Locked data_update tests:
PYTHONPATH=data_update python3 -B -m unittest discover -s data_update/tests
```

### 4.3 v2 Endpoints, Rollout Flags & Browser/Quota End-to-End Checks (`http://127.0.0.1:8080`)
Verify the v2 endpoints behind Nginx (`/api/v2/` proxied alongside `/api/v1/`):
```bash
# Published catalog, appointments, and read-only usage (no quota deduction):
curl -sS "$BASE/api/v2/disciplines"
curl -sS "$BASE/api/v2/advisors?discipline=cs&sort=rank&order=asc&page=1&page_size=30"
curl -sS "$BASE/api/v2/usage"

# Rollout feature gates (set in .env / compose.yaml and restart backend):
#   V2_MATCHING_ENABLED=false   -> unmounts /api/v2/matches and /api/v2/matches/reorder (returns 404)
```
Against a disposable loopback stack with `APP_ENV=test`, `database/mock/seed.sql` and `ai/tests/offline_server.py`:
```bash
# Scoped semantic match, guest cookie isolation (410 cross-guest), Idempotency-Key replay/conflict (409),
# stale X-Release-ID draft rejection (409), and middle-draft template fallback refund:
JL_TEST_URL="http://127.0.0.1:29863" JL_LOCAL_MODEL=1 node frontend/v2-quota.cjs

# Headless browser E2E (merged two-tab nav, reorder without re-charging, grouping, sequential drafts, 390px/1280px layout):
JL_TEST_URL="http://127.0.0.1:29863" JL_LOCAL_MODEL=1 CHROME_BIN=/path/to/chrome node frontend/v2-smoke.cjs
```

Before rollout, review TLS termination, trusted proxy ranges, log retention and external provider terms. See the [deployment guide](../../deploy/README.md).

### 4.4 Offline recommendation review

See the [blind review protocol and synthetic recall measurements](../evaluation/README.md) for ranking inputs, randomized grading, eligibility checks, repeat labels and metric denominators. Run `python3 -B -m unittest backend.evaluation.test_blind` from the repository root.

### 4.5 Reproducing the synthetic concurrency test

Use a disposable Redis Unix socket dedicated to this run. The optional test allocates a synthetic catalog of 300,000 appointments across five test disciplines and 100 schools. Fifty concurrent workers issue approximately four filtered list requests for each keyword match. A single school selects 3,000 appointments. The cold pair prepares the directory and runs the first two requests before timed sampling.

```sh
cd backend
GOMAXPROCS=2 GIN_MODE=release JL_LOAD_DURATION=15m JL_TEST_REDIS_SOCKET="$REDIS_SOCKET" \
  nice -n 10 go test -timeout=18m -count=1 -v ./internal/handler -run '^TestCatalogLoad$'
```

The test uses the actual Go handlers and Redis session writes, an in-memory catalog, and local keyword recall. It bypasses MySQL, HTTP transport, authentication middleware, Nginx, the embedding service and the LLM. Do not use these measurements as production latency guarantees. For a deployed test, record end-to-end latency and timings for each stage and include quota, provider errors and anonymized resource usage in the report.

Local runs on 2026-12-22 used Go 1.27.5, Redis 8.0.6 and GOMAXPROCS=2. Both completed without failed requests.

| Revision | Duration | Cold pair | Browse count | Browse p95 | Keyword count | Keyword p95 |
|---|---:|---:|---:|---:|---:|---:|
| 40d6bab | 15 min | 23.61 ms | 3,179,868 | 0.367 ms | 794,992 | 80.71 ms |
| 70b08e2 | 10 s | 23.97 ms | 35,263 | 0.367 ms | 8,840 | 79.09 ms |

The short run checks the later code with the same workload. Only the first revision completed the full 15-minute interval.

## 微电子集成核验

按[数据库说明](../../database/README.md#微电子)准备隔离实例。使用仅指向临时 MySQL 的 `MYSQL_TEST_COMMAND` 和以 `/jiaoliu` 结尾的 `TEST_MYSQL_DSN`。Go 匹配测试要求新建的空 Redis Unix 套接字，每次全量复跑使用独立实例，避免之前的访客配额影响断言。

```bash
python3 -m unittest database.test_micro database.test_math_release
(cd backend && go test -race ./internal/discipline ./internal/recommendation ./internal/handler)
(cd ai && python -m pytest -q tests/test_retrieval.py)
node --test frontend/preferences.test.cjs
```

浏览器端到端测试使用单独的本机测试服务，开启微电子并关闭外部模型。将 `database.test_micro.fixture(Path(directory), 32)` 生成的样例导入临时库，配置可用 Redis、同源地址及 Host。安装 playwright-core 并配置 CHROME_BIN。脚本从本地加载静态页面，将 API 请求发给真实 Go 服务。仅在隔离实例上运行。

```bash
JL_TEST_URL=http://127.0.0.1:39676/ node frontend/micro-smoke.cjs
```

### 2026-12-23 隔离结果

- MySQL 8.4、Redis、Go 和 Chromium 验证三学科共存、微电子筛选、结构化评分、重排、收藏与模板起草。独立 API 角色无法读取原始署名，AI 角色无法读取档案，导入角色无法读取 CS 导师。模拟向量首轮写入 3,015 条，次轮全部跳过。持久化 Chroma 测试覆盖跨学科同名 ID、错误快照和关键词降级条件。
- 合成压力样例为一所学校 3,015 名导师、6,030 个方向关联、同一篇论文的 3,015 条署名。离线校验约 91 ms，首次导入约 320 ms，相同内容重试约 6 ms。该次为导入函数计时，未含事后九表核验。测试库多批次 InnoDB 索引约 5.58 MiB。
- 按任职查询署名和方向标签，MySQL 本机套接字使用 PyMySQL 各运行 30 次。下表单位为毫秒，含读取结果。首次查询未清空缓冲池。数据分布单一，不能推断真实全校性能。

| 任职数 | 首次 | p95 |
|---:|---:|---:|
| 1 | 0.570 | 0.322 |
| 20 | 0.244 | 0.202 |
| 100 | 0.774 | 0.943 |
| 3,015 | 9.245 | 9.302 |

`EXPLAIN ANALYZE` 显示单人按主键查找，批量采用范围读取。所有导师均有 EDA 标签时，按该标签查询仍扫描同批次的 6,030 条关联。在线目录采用批量查询及内存筛选，暂不为年份和引用量额外建索引。真实数据到位后另测稀有标签、跨校过滤、冷启动内存和高并发延迟。

### 正式开放前

核对真实导出中的逐校人数、标签覆盖、署名、来源告警和引用观测日期。对短标签、无引用、共著、预印本、跨校同名及同日修订逐项抽查。按[盲评流程](../evaluation/README.md)记录前十召回、NDCG、前五命中、解释准确率和分方向覆盖，评估衰减与预设权重。现场验证 HTTPS、代理、账号权限、外部数据授权、限额及回退。未完成以上核验时维持微电子关闭。

## 生物集成核验

按[生物数据库说明](../../database/README.md#生物biology)准备隔离实例后运行：

```bash
PYTHONPATH=data_update python3 -B -m unittest discover -s data_update/tests
python3 -B -m unittest database.test_bio
(cd backend && go test -race ./internal/discipline ./internal/recommendation ./internal/handler)
(cd ai && ANONYMIZED_TELEMETRY=FALSE python -m pytest -q tests/test_retrieval.py tests/test_sync_vectors.py)
```

正式开启 `bio` 前，需完成 18 校真实采集、`database.import_bio` 离线对账、分面覆盖率与归属抽检，以及外部模型发送授权核准；生产环境未完成前须显式设置 `V2_DISCIPLINES=cs,math,microelectronics` 或更小子集排除生物，且 `BIO_VECTOR_SYNC_ENABLED=false`。

---

## 5. Preflight, Data Governance, Observability & Evaluation Verification

### 5.1 Repository Hygiene, Subject Contract, Compose & Nginx Preflight
```bash
python3 ../scripts/check_repo_hygiene.py
python3 ../scripts/check_compose.py
PYTHONPATH=.. python3 -B -m unittest scripts.test_subjects scripts.test_doctor backend.evaluation.test_blind backend.evaluation.test_calibrate

# Redacted deployment preflight (add --production for deploy/*.yaml, --live against running containers):
python3 ../scripts/doctor.py
```

### 5.2 Restricted-Role Governance, Campus Domains, AI Overlay & Admin Browser Tests
Against a disposable MySQL 8.4 instance loaded with `schema.sql`, `mock/seed.sql`, `mail_admin.sql`, `roles.sql`, all subject `*_schema.sql`/`*_roles.sql`/`*_admin.sql`, `rankings_schema.sql`, `rankings_roles.sql`, `governance.sql`, and `governance_roles.sql`:
```bash
# Verify jl_ai can read public overlay columns of advisor_revisions but is denied private actor/reason columns.
# Verify Go restricted-role operations, governance revisions, campus domain CRUD, and runtime SLO aggregation:
(cd backend && OPS_DISPOSABLE=1 LOCAL_ONLY=true \
  TEST_APP_DSN="$APP_DSN" ADMIN_DSN="$ADMIN_DSN" MAIL_DSN="$MAIL_DSN" \
  ADMIN_REDIS_URL="$SESS_REDIS" REVOCATION_REDIS_URL="$REVOKE_REDIS" \
  TEST_MAILPIT="$MAILPIT_SMTP" TEST_MAILPIT_HTTP="$MAILPIT_HTTP" \
  go test -race -p 1 -count=1 ./internal/mailer ./internal/ops ./internal/service ./internal/discipline)

# Verify AI governance overlay and structured JSON request tracing:
(cd ai && ANONYMIZED_TELEMETRY=FALSE pytest -q tests)

# Verify Admin Data Maintenance 5-tab UI (quality scorecards, anomaly drill-down, revisions, ticket resolution, campus CRUD, runtime alerts):
NODE_PATH="$PLAYWRIGHT_PATH" CHROME_BIN="$CHROME_BIN" node --test admin/maintenance.test.cjs frontend/preferences.test.cjs
```

### 5.3 2026-12-25 最终交付复验记录

- **完整端到端浏览器联测（隔离回环 MySQL 8.4 + 3×Redis 7 + Mailpit + Chromium）**：
  - `go test -race -p 1 -count=1 -tags=integration ./cmd/server -run '^TestAccountAdminBrowser$'`（调用 [admin/smoke.cjs](../../admin/smoke.cjs)）：**通过**（完整覆盖注册→Mailpit 确认链接→邮箱登录→反馈工单提交→管理站 TLS 登录与 `__Host-admin` Cookie 隔离→认领工单→内部备注隔离→公开回复→登出→会话密码重置与旧令牌吊销）。
  - 受限角色 Go 集成测试（`./internal/mailer`、`./internal/ops` 含 `TestGovernanceRestrictedRoles`、`./internal/service`）：**全部通过**。
  - 主站与管理站 Playwright 契约测试（`frontend/preferences.test.cjs` + `admin/maintenance.test.cjs`，13 项）：**全部通过**；前端契约与回环冒烟（`frontend/test.cjs` + `frontend/smoke.cjs`，42 项）：**全部通过**。
- **四学科数据现状与体检**：
  - `python3 ../scripts/doctor.py --live`：**0 errors, 9 warnings**（全部为开发环境凭据提示、嵌入日额度为 0 及缺少 `OPENALEX_API_KEY`）。
  - 在线目录 `/api/v2/disciplines` 四学科均已发布：CS（30 校 / 3,032 任职 / 71,029 论文）、Math（5 校 / 1,050 任职 / 1,165 论文）、Microelectronics（30 校 / 514 任职 / 10,247 论文，因未配置 `OPENALEX_API_KEY`/`S2_API_KEY` 且 Google Scholar 限流，当前引用观测为 0，排序引擎已显式置空引用维度）、Bio（16 校核验快照 `2e0f92ca...` / 840 任职 / 3,544 分面 / 7,851 研究依据 / 40 条核验招生 / 12,586 论文；UNC `HTTP 403` 与 UW `HTTP 429` 依站点访问策略未绕过、保持显式排除）。
- **最终安全复扫与发布打包（`HEAD=e7ca590`）**：
  - `aquasec/trivy:0.65.0` 离线代码库扫描（`vuln,secret`, `HIGH,CRITICAL`）：**0 发现**。
  - 全部 7 个生产镜像（`backend`、`admin`、`mail-worker`、`nginx`、`admin-gateway`、`ai`、`data-update`）Trivy 扫描（`--ignore-unfixed --severity HIGH,CRITICAL`）：**0 发现**。
  - `PYTHONPATH=.. python3 -B -m scripts.package_release --output dist` 生成 `dist/jiaoliu-e7ca590bd52be9dfa3a9510a40acc2c560c7864e.tar.gz` 及 `.sha256`，解压后通过 SHA-256 校验、`check_compose.py` 与 `doctor.py --help`。
