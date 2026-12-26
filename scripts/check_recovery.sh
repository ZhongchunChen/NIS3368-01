#!/usr/bin/env bash
# Only new, disposable containers. No access to existing volumes or Compose services.
set -euo pipefail
cd "$(dirname "$0")/../src"
tmp=$(mktemp -d)
containers=()
cleanup() {
  for id in "${containers[@]}"; do docker rm -fv "$id" >/dev/null || true; done
  rm -rf "$tmp"
}
trap cleanup EXIT
password=$(openssl rand -hex 20)
export MYSQL_PWD="$password"
start_mysql() {
  local id i
  id=$(docker run -d -p 127.0.0.1::3306 -e MYSQL_ROOT_PASSWORD="$password" -e MYSQL_ROOT_HOST=% mysql:8.4)
  containers+=("$id")
  addr=$(docker port "$id" 3306/tcp)
  db=(mysql --no-defaults --protocol=TCP -h127.0.0.1 -P"${addr##*:}" -BN --default-character-set=utf8mb4)
  for i in {1..90}; do
    if "${db[@]}" -uroot -e 'SELECT 1' >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo "MySQL startup timeout" >&2
  exit 1
}
snapshot() {
  local tables
  tables=$("${db[@]}" -uroot -e "SELECT CONCAT(table_schema,'.',table_name) FROM information_schema.tables
    WHERE table_schema IN ('jiaoliu','jl_management') AND table_type='BASE TABLE' ORDER BY 1")
  test -n "$tables"
  printf 'CHECKSUM TABLE %s EXTENDED;\n' "$(echo "$tables" | paste -sd,)" | "${db[@]}" -uroot > "$1"
  if grep -q 'NULL' "$1"; then exit 1; fi
}
start_mysql
for f in schema mock/seed mail_admin; do "${db[@]}" -uroot < "database/$f.sql"; done
for f in math_schema micro_schema bio_schema rankings_schema governance; do
  "${db[@]}" -uroot jiaoliu < "database/$f.sql"
done
"${db[@]}" -uroot jiaoliu -e "INSERT INTO campus_domains VALUES ('campus.test','Test Campus')"
snapshot "$tmp/before"
docker exec "${containers[0]}" sh -ec 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysqldump -uroot --single-transaction --hex-blob --set-gtid-purged=OFF --databases jiaoliu jl_management' > "$tmp/backup.sql"
"${db[@]}" -uroot jiaoliu -e "INSERT INTO campus_domains VALUES ('later.test','After Backup')"
echo "backup_bytes=$(wc -c < "$tmp/backup.sql")"
start=$(date +%s%3N)
start_mysql
ready=$(date +%s%3N)
"${db[@]}" -uroot < "$tmp/backup.sql"
imported=$(date +%s%3N)
snapshot "$tmp/after"
diff -u "$tmp/before" "$tmp/after"
test "$("${db[@]}" -uroot jiaoliu -e "SELECT domain FROM campus_domains WHERE domain IN ('campus.test','later.test')")" = campus.test
echo "tables=$(wc -l < "$tmp/after") checksums matched; before marker present, later marker absent"
for f in roles {math,micro,bio}_{roles,admin} rankings_roles governance_roles; do
  "${db[@]}" -uroot jiaoliu < "database/$f.sql"
done
check_role() {
  local role=$1 login=${1}_test
  "${db[@]}" -uroot -e "CREATE USER '$login' IDENTIFIED BY '$password'; GRANT $role TO $login; SET DEFAULT ROLE $role TO $login"
  test "$("${db[@]}" -u"$login" -e "SELECT CURRENT_ROLE()")" = "\`$role\`@\`%\`"
  "${db[@]}" -u"$login" -e "SELECT $2 LIMIT 0"
  if "${db[@]}" -u"$login" -e "SELECT $3 LIMIT 0" 2>"$tmp/error"; then
    echo "$role: prohibited column accessible" >&2; exit 1
  fi
  grep -Eq 'ERROR (1142|1143) ' "$tmp/error" || { cat "$tmp/error"; exit 1; }
  echo "$role: allowed and denied reads verified"
}
check_role jl_api 'email FROM jiaoliu.users' 'reason FROM jiaoliu.advisor_revisions'
check_role jl_ai 'manual_value FROM jiaoliu.advisor_revisions' 'reason FROM jiaoliu.advisor_revisions'
check_role jl_mail 'email FROM jiaoliu.users' 'password_hash FROM jiaoliu.users'
check_role jl_admin 'reason FROM jiaoliu.advisor_revisions' 'password_hash FROM jiaoliu.users'
for pair in import:faculty math_import:math_snapshots micro_import:micro_snapshots bio_import:bio_snapshots ranking_import:ranking_releases; do
  check_role "jl_${pair%:*}" "* FROM jiaoliu.${pair#*:}" 'email FROM jiaoliu.users'
done
echo "startup_ms=$((ready-start)) import_ms=$((imported-ready)) verified_ms=$(($(date +%s%3N)-start))"

# Check write-only revocation access on the application instance. A clean
# restart with RDB disabled checks the AOF path independently of MySQL.
redis_id=$(docker run -d -p 127.0.0.1::6379 redis:7-alpine redis-server --requirepass "$password" \
  --appendonly yes --save "" --maxmemory-policy noeviction \
  --user jl_revoke on ">$password" '%W~jiaoliu:auth:invalidate:*' +set +ping)
containers+=("$redis_id")
redis_probe() {
  docker exec -e REDISCLI_AUTH="$password" "$redis_id" redis-cli --raw "$@"
}
redis_ready() {
  for _ in {1..50}; do
    if redis_probe ping 2>/dev/null | grep -qx PONG; then return; fi
    sleep 0.1
  done
  echo 'Redis startup timeout' >&2
  exit 1
}
redis_ready
marker=jiaoliu:auth:invalidate:fixture
redis_probe CONFIG GET maxmemory-policy | grep -qx noeviction
redis_probe --user jl_revoke SET "$marker" revoked | grep -qx OK
redis_probe --user jl_revoke GET "$marker" | grep -q '^NOPERM'
redis_probe --user jl_revoke SET outside:fixture blocked | grep -q '^NOPERM'
redis_start=$(date +%s%3N)
docker restart "$redis_id" >/dev/null
redis_ready
test "$(redis_probe GET "$marker")" = revoked
echo "Redis ACL, noeviction and AOF marker passed; restart_read_ms=$(($(date +%s%3N)-redis_start))"
export TEST_REDIS_ADDR=$(docker port "$redis_id" 6379/tcp)
export TEST_REDIS_PASSWORD="$password"
export TEST_MYSQL_DSN="root:$password@tcp($addr)/jiaoliu"
(cd backend && go test -race -count=1 -p 1 -tags=integration ./cmd/server ./internal/repository \
  -run '^(TestHTTPIntegration_SnapshotsFiltersAndSchools|TestMySQLIntegration_SchemaAndMockSeed)$')

# Optional loopback SMTP capture with Mailpit-compatible latest message endpoint.
if [[ ${1:-} == --mail ]]; then
  for port in "${SMTP_PORT:?}" "${INBOX_PORT:?}"; do [[ $port =~ ^[0-9]{1,5}$ ]]; done
  export TEST_MAILPIT="127.0.0.1:$SMTP_PORT" TEST_MAILPIT_HTTP="http://127.0.0.1:$INBOX_PORT"
  export APP_ENV=development LOCAL_ONLY=true OPS_DISPOSABLE=1
  export TEST_APP_DSN="jl_api_test:$password@tcp($addr)/jiaoliu"
  export ADMIN_DSN="jl_admin_test:$password@tcp($addr)/jiaoliu"
  export MAIL_DSN="jl_mail_test:$password@tcp($addr)/jiaoliu"
  id=$(docker run -d -p 127.0.0.1::6379 redis:7-alpine redis-server --requirepass "$password")
  containers+=("$id")
  export ADMIN_REDIS_URL="redis://:$password@$(docker port "$id" 6379/tcp)"
  export REVOCATION_REDIS_URL="redis://jl_revoke:$password@$TEST_REDIS_ADDR"
  cd backend
  go test -race -p 1 -v -count=1 ./internal/mailer ./internal/ops ./internal/service \
    -run '^Test(ActionLifecycle|ResendExpiryAndDeletion|SMTPRefusal|GovernanceRestrictedRoles|Operations|MonitorAggregation|ProfileChanges)$'
fi
