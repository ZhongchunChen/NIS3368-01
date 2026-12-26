#!/usr/bin/env bash
# Isolated gateway regression with a local echo upstream and disposable TLS key.
# No host ports, production credentials or external traffic.
set -euo pipefail
cd "$(dirname "$0")/../src"
tmp=$(mktemp -d)
trap 'if [[ -n ${gateway:-} ]]; then docker rm -f "$gateway" >/dev/null; fi; rm -rf "$tmp"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=probe.test \
  -keyout "$tmp/privkey.pem" -out "$tmp/fullchain.pem" 2>/dev/null
cat > "$tmp/echo.conf" <<'CONF'
server {
    listen 127.0.0.1:8080;
    return 200 "seen=$http_x_real_ip|$http_x_forwarded_for|$http_x_forwarded_proto|$http_forwarded|$http_x_forwarded_host|$http_x_forwarded_port|$http_x_internal_token|$http_x_ai_budget_ms|end";
}
CONF
# Substitute only Docker service discovery and virtual hosts for this fixture.
sed -e 's/${APP_EDGE_HOSTS}/probe.test/' -e 's/backend:8080/127.0.0.1:8080/' \
  -e '/^http {/a\    include /certs/echo.conf;' nginx/nginx.conf > "$tmp/public.conf"
sed -e 's/${ADMIN_HOST}/probe.test/' -e 's/admin:8080/127.0.0.1:8080/' nginx/admin.conf > "$tmp/admin.conf"
for site in public admin; do
  if [[ $site == public ]]; then
    limit=64
    path=/api/v2/health
    mounts=(-v "$tmp/public.conf:/etc/nginx/nginx.conf:ro" -v "$PWD/deploy/https.conf:/etc/nginx/jiaoliu/https.conf:ro")
  else
    limit=32
    path=/ops/v1/session
    mounts=(-v "$tmp/admin.conf:/etc/nginx/conf.d/default.conf:ro" -v "$tmp/echo.conf:/etc/nginx/conf.d/echo.conf:ro")
  fi
  docker run --rm --network none --add-host probe.test:127.0.0.1 --entrypoint sh -v "$tmp:/certs:ro" "${mounts[@]}" \
    -e "TEST_PATH=$path" nginx:alpine -ec '
    nginx -t
    nginx
    wget --no-check-certificate -S -O /tmp/result \
      --header="Forwarded: for=fixture" --header="X-Forwarded-Host: fixture" \
      --header="X-Forwarded-Port: 1111" --header="X-Internal-Token: fixture" \
      --header="X-AI-Budget-Ms: 1" --header="X-Forwarded-For: fixture" \
      --header="X-Real-IP: fixture" --header="X-Forwarded-Proto: http" \
      "https://probe.test$TEST_PATH" 2>/tmp/response || { cat /tmp/response; exit 1; }
    grep -Fx "seen=127.0.0.1|127.0.0.1|https||||||end" /tmp/result
    grep -i "strict-transport-security: max-age=86400" /tmp/response
    grep -i "permissions-policy: camera=()" /tmp/response
    grep -i "cross-origin-resource-policy: same-origin" /tmp/response
    grep -i "cross-origin-opener-policy: same-origin-allow-popups" /tmp/response
    '
  if [[ ${1:-} == --limits ]]; then
    gateway=$(docker run --rm -d --network none --entrypoint nginx -v "$tmp:/certs:ro" "${mounts[@]}" nginx:alpine -g 'daemon off;')
    docker run --rm --network "container:$gateway" -v "$tmp/fullchain.pem:/certs/fullchain.pem:ro" \
      -v "$PWD/../scripts/check_gateway_limits.py:/check.py:ro" python:3.12-slim python /check.py "$path" "$limit"
    docker rm -f "$gateway" >/dev/null
    gateway=
  fi
  echo "$site gateway passed"
done
