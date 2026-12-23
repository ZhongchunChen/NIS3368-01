# Jiaoliu Backend & Full-Stack Verification Runbook

This runbook verifies the full Jiaoliu stack (`nginx` -> `backend` -> `mysql` + `redis` + `ai`) against the frontend interaction contract (`docs/frontend/api.md`), security baseline (`docs/frontend/security.md` `S01–S12`), outreach template rules (`docs/frontend/outreach_templates.md`), and database contract (`database/schema.sql`).

## 1. Automated Unit & Integration Test Suites

### Go Backend (Unit + Race Detector)
```bash
cd backend
go vet ./...
go test -race -v ./...
go build ./...
```

### Go Backend (Live MySQL + Redis Integration)
Requires the mock MySQL container (`127.0.0.1:3307`, `database/mock/compose.yaml`) and dev Redis (`127.0.0.1:6379`, `compose.dev.yaml`):
```bash
cd backend
go test -tags=integration -race -v ./cmd/server -run TestHTTPIntegration_SnapshotsFiltersAndSchools
```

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

### Load Mock Seed Data (for Smoke Testing)
```bash
sudo docker compose exec -T mysql \
  sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' \
  < database/mock/seed.sql
```

### Vector Synchronization (Automatic + On-Demand After Snapshot Import)
The `ai` service runs an **in-process background vector sync scheduler** automatically on startup and every `VECTOR_SYNC_INTERVAL_SECONDS` (default `300s`) sharing the live `ChromaVectorStore` instance. Whenever a new snapshot is imported into MySQL (e.g., via `database/init_mysql.py` or `seed.sql`), the scheduler picks it up automatically with zero SQLite lock contention.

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

## 4. v2 Release-Backed Directory, Personalized Matching & Rollout Verification

### 4.1 Immutable Release Migration, Roles & Offline Indexing
For existing databases, apply `database/migrations/001_releases.sql` (fresh databases include `data_releases` and `active_release` in `database/schema.sql`) and least-privilege roles from `database/roles.sql`:
```bash
mysql -h 127.0.0.1 -P 3307 -u root -p jiaoliu < database/migrations/001_releases.sql
mysql -h 127.0.0.1 -P 3307 -u root -p < database/roles.sql
```
Stage, index (using the locked Python 3.12 AI environment), and atomically activate a verified snapshot release (see `database/README.md` for full rollback steps with `001_rollback.sql`):
```bash
python3 -m database.releases --source "$SNAPSHOT_DIR" --revision r1 --output "$PRIVATE/release.json" > "$PRIVATE/stage.sql"
mysql -h 127.0.0.1 -P 3307 -u root -p jiaoliu < "$PRIVATE/stage.sql"
(cd ai && ANONYMIZED_TELEMETRY=FALSE python -m worker.index_release "$PRIVATE/release.json")
python3 -m database.releases --activate "$RELEASE_ID" | mysql -h 127.0.0.1 -P 3307 -u root -p jiaoliu
```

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
#   V2_WORKSPACE_ENABLED=false  -> frontend falls back to v1 workspace while keeping v2 APIs testable
#   V2_MATCHING_ENABLED=false   -> unmounts /api/v2/matches and /api/v2/matches/reorder (returns 404)
```
Against a disposable loopback stack with `APP_ENV=test`, `python -m database.mock.v2_fixture /private/test.json --disposable-test-db` and `ai/tests/offline_server.py`:
```bash
# Scoped semantic match, guest cookie isolation (410 cross-guest), Idempotency-Key replay/conflict (409),
# stale X-Release-ID draft rejection (409), and middle-draft template fallback refund:
JL_TEST_URL="http://127.0.0.1:29863" JL_LOCAL_MODEL=1 node frontend/v2-quota.cjs

# Headless browser E2E (merged two-tab nav, reorder without re-charging, grouping, sequential drafts, 390px/1280px layout):
JL_TEST_URL="http://127.0.0.1:29863" JL_LOCAL_MODEL=1 CHROME_BIN=/path/to/chrome node frontend/v2-smoke.cjs
```
Security review records, residual production risks (TLS termination, trusted proxy CIDR narrowing, log retention, and external provider terms), and incident response steps are maintained in `docs/security_review.md`.

### 4.4 Offline recommendation review

See the [blind review protocol and synthetic recall measurements](../evaluation/README.md) for ranking inputs, randomized grading, eligibility checks, repeat labels and metric denominators. Run `python3 -B -m unittest backend.evaluation.test_blind` from the repository root.

### 4.5 Reproducing the synthetic concurrency test

Use a disposable Redis Unix socket dedicated to this run. The optional test allocates a synthetic catalog of 300,000 appointments across five test disciplines and 100 schools. Fifty concurrent workers issue approximately four filtered list requests for each keyword match. A single school selects 3,000 appointments. The cold pair prepares the directory and runs the first two requests before timed sampling.

```sh
cd backend
GOMAXPROCS=2 GIN_MODE=release JL_LOAD_DURATION=15m JL_TEST_REDIS_SOCKET="$REDIS_SOCKET" \
  nice -n 10 go test -timeout=18m -count=1 -v ./internal/handler -run '^TestCatalogLoad$'
```

The test uses the actual Go handlers and Redis session writes, an in-memory catalog, and local keyword recall. It bypasses MySQL, HTTP transport, authentication middleware, Nginx, the embedding service and the LLM. Do not use these measurements as production latency guarantees. For a deployed test, compare wall time with the [stage measurements](../../docs/security_review.md) and include quota, provider errors and anonymized resource usage in the report.

Local runs on 2026-12-22 used Go 1.27.5, Redis 8.0.6 and GOMAXPROCS=2. Both completed without failed requests.

| Revision | Duration | Cold pair | Browse count | Browse p95 | Keyword count | Keyword p95 |
|---|---:|---:|---:|---:|---:|---:|
| 40d6bab | 15 min | 23.61 ms | 3,179,868 | 0.367 ms | 794,992 | 80.71 ms |
| 70b08e2 | 10 s | 23.97 ms | 35,263 | 0.367 ms | 8,840 | 79.09 ms |

The short run checks the later code with the same workload. Only the first revision completed the full 15-minute interval.
