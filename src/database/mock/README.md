# 离线集成测试样本

`seed.sql` 提供固定的账号、导师、日期和排名，供 Go、数学快照和 CI 断言使用。`v2_fixture.py` 生成离线向量测试输入。开发库默认不加载样本。日常开发使用[采集脚本](../../backend/README.md#本地开发与测试)。

从源码目录（仓库内的 `src/`）执行以下命令。使用全新的测试项目和独立端口，避免向已有开发库导入样本。

```bash
fixture_project="jl-fixture-$(date +%s)-$$"
fixture_compose() {
  MYSQL_PORT=13307 REDIS_PORT=16379 docker compose -p "$fixture_project" \
    --env-file .env.example -f compose.dev.yaml "$@"
}
fixture_compose up -d --wait
fixture_compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' < database/mock/seed.sql
(
  cd backend
  export TEST_MYSQL_DSN='jiaoliu:mock-password@tcp(127.0.0.1:13307)/jiaoliu'
  export TEST_REDIS_ADDR=127.0.0.1:16379 TEST_REDIS_PASSWORD=dev-redis-password
  go test -tags=integration -race ./internal/repository ./cmd/server -run 'MySQLIntegration|TestHTTPIntegration_SnapshotsFiltersAndSchools'
)
```

确认测试结束后，在同一终端执行 `fixture_compose down -v` 清理本次测试项目和测试卷。
