# Local MySQL fixtures for backend development

This setup runs MySQL 8.4 with the database team's unchanged [schema](../schema.sql)
and a small, fictional [seed](seed.sql). It uses the same tables, keys, foreign
keys, and nullability as the real database. The seed is for backend tests; it is
not an output of `自动更新/` and must not be passed to `init_mysql.py --dry-run`.

## Start

From the repository root:

```sh
docker compose -f 数据库/mock/compose.yaml up -d
docker compose -f 数据库/mock/compose.yaml ps
```

Connect your backend to `127.0.0.1:3307`, database `jiaoliu`, user `jiaoliu`,
password `mock-password`. The port is bound to localhost only. The container
uses MySQL 8.4 and initializes the official schema before the seed. These
credentials are development fixtures and must never be used in deployment.

The seed has two schools, three faculty records, two papers, one shared paper
with two faculty associations, one admission notice, and two users. The active
user is `student@example.test`; the blocked user is `blocked@example.test`.
Both have password `Password123!`. The snapshot date is `2026-12-07`.
All URLs use `example.test` and are intentionally nonfunctional.

## Inspect

```sh
docker compose -f 数据库/mock/compose.yaml exec mysql \
  mysql -u jiaoliu -pmock-password jiaoliu \
  -e 'SHOW TABLES; SELECT snapshot_date, COUNT(*) FROM faculty GROUP BY snapshot_date;'
```

From the host, the installed MySQL client can connect with:

```sh
mysql -h 127.0.0.1 -P 3307 -u jiaoliu -p jiaoliu
```

## Stop or reset

```sh
docker compose -f 数据库/mock/compose.yaml down
```

Data persists in the Compose volume. To discard only this mock database and
recreate it from the schema and seed:

```sh
docker compose -f 数据库/mock/compose.yaml down -v
docker compose -f 数据库/mock/compose.yaml up -d
```

Docker initialization scripts run only when the volume is empty. Run the reset
commands after changing `schema.sql` or `seed.sql`.
