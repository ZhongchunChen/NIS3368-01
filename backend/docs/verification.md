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
