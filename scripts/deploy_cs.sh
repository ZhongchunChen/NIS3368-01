#!/bin/sh
# Existing SQL snapshots suffice. No importer or archive required.
set -eu
cd "$(dirname "$0")/../src"
docker compose config -q
docker compose up -d --build --wait ai backend nginx data-update
docker compose exec -T ai python - <<'PY'
import json
from urllib.request import Request, urlopen

def get(path):
    with urlopen(Request("http://nginx/api/" + path, headers={"Host": "127.0.0.1:8080"}), timeout=45) as result:
        return json.load(result)["data"]

cs = get("v2/advisors?discipline=cs&page_size=1")
old = get("v1/advisors?page_size=1")
for name, data in (("v1", old), ("v2", cs)):
    print(name, data["snapshotDate"], data["total"])
if not cs["total"] or cs["snapshotDate"] != old["snapshotDate"] or cs["total"] != old["total"]:
    raise SystemExit("请检查 CS 快照、测试数据标记及查询缓存。")
PY
