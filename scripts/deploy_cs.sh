#!/bin/sh
# Run from an account with access to the target Docker daemon.
set -eu
cd "$(dirname "$0")/.."
docker compose config -q
docker compose build ai backend data-update
docker compose run --rm --no-deps --entrypoint python data-update -m data_update.check_release --preflight
docker compose up -d --wait ai backend nginx
docker compose up -d data-update
docker compose exec -T data-update python -m data_update.check_release
