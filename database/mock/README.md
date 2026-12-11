# Local MySQL fixtures for backend development

This setup runs MySQL 8.4 with the database team's unchanged [schema](../schema.sql)
and a small, fictional [seed](seed.sql). It uses the same tables, keys, foreign
keys, and nullability as the real database.

## Start

From the repository root:

```sh
docker compose -f database/mock/compose.yaml up -d
docker compose -f database/mock/compose.yaml ps
```

The mock database is open at `127.0.0.1:3307`, database `jiaoliu`, user `jiaoliu`,
password `mock-password`.

## Inspect

```sh
docker compose -f database/mock/compose.yaml exec mysql \
  mysql -u jiaoliu -pmock-password jiaoliu \
  -e 'SHOW TABLES; SELECT snapshot_date, COUNT(*) FROM faculty GROUP BY snapshot_date;'
```

From the host, the installed MySQL client can connect with:

```sh
mysql -h 127.0.0.1 -P 3307 -u jiaoliu -p jiaoliu
```

## Stop or reset

```sh
docker compose -f database/mock/compose.yaml down
```

Data persists in the Compose volume. To discard only this mock database and
recreate it from the schema and seed:

```sh
docker compose -f database/mock/compose.yaml down -v
docker compose -f database/mock/compose.yaml up -d
```

Docker initialization scripts run only when the volume is empty. Run the reset
commands after changing `schema.sql` or `seed.sql`.
