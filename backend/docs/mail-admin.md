# 邮件服务与独立管理站

三个入口分别为 [主站](../cmd/server)、[管理站](../cmd/admin) 和 [邮件 Worker](../cmd/mail-worker)。管理站与应用站使用不同的主机名。两者可分别启动，管理站直接访问私网 MySQL 和 Redis。Worker 可独立停启，主站与管理站只在各自的业务事务中入队。

## 1. 升级 MySQL 8.4

先备份 `jiaoliu` 和已有的 `jl_management`。两个库须位于同一 MySQL 实例，以便封禁与审计原子提交。先核对 `SELECT public_id FROM jiaoliu.users WHERE role=9`，为需要管理权限的人员另行开通账号。迁移会将旧管理角色降为学生并递增令牌版本。新主站同时拒绝旧角色 JWT。

本地全栈和宿主机开发环境的新卷已挂载建表脚本。已有卷或手工安装在 `schema.sql` 之后执行以下步骤。命令从仓库根目录运行，`migration` 是本机配置的迁移登录名。

```sh
mysql --login-path=migration < database/mail_admin.sql
mysql --login-path=migration < database/roles.sql
```

已有数学、微电子、生物表时，按需执行 `database/math_admin.sql`、`database/micro_admin.sql`、`database/bio_admin.sql`。缺少的学科显示空值。另按原流程为主站和 AI 执行学科角色脚本。

分别创建三个私网登录名，分配默认角色。以下语句假定登录名已经创建，请使用部署环境实际的主机限定符。检查 `SHOW GRANTS`，避免旧账号继承整个库的额外权限。

```sql
GRANT jl_api TO 'app_svc'@'%';
GRANT jl_mail TO 'mail_svc'@'%';
GRANT jl_admin TO 'admin_svc'@'%';
SET DEFAULT ROLE jl_api TO 'app_svc'@'%';
SET DEFAULT ROLE jl_mail TO 'mail_svc'@'%';
SET DEFAULT ROLE jl_admin TO 'admin_svc'@'%';
```

`campus_domains(domain,school)` 初始为空。运维审核后按小写完整域名逐行登记，每个子域名单独批准。验证事务将合格用户升至等级 2，沿用当日计数。普通邮箱验证保留基础额度。配额页和 v2 用量以主站当前用户资料为准，管理站只展示配额等级。

### 账户编辑与邮箱换绑

已有库升级时，依次重跑上面的 mail_admin.sql 和 roles.sql，新增 email_changes 表和昵称更新权限。主站下列接口均要求登录、同源 JSON 请求，并复用账户限流。

- POST `/api/v1/users/me/nickname` 接收 `{"nickname":"新昵称"}`，最多 64 字符，传空字符串可清除昵称。成功返回更新后的用户资料。
- POST `/api/v1/users/me/email` 接收 `{"email":"new@example.org","currentPassword":"当前密码"}`。每个账号滚动 30 天最多成功换绑 3 次，失败不会计数。成功后旧邮箱的验证和重置链接失效，取消尚未完成的旧地址邮件，所有会话需重新登录。新邮箱未验证，教育认证清除，配额恢复基础等级，保留当日已用次数。用新邮箱登录后，在账户信息页请求验证邮件。
- 用户通过页脚进入 `#feedback`，导师信息勘误会携带任职编号。

## 2. 本机双站与 Mailpit

下列配置用于隔离开发环境。分别运行 `openssl rand -base64 32` 生成发件箱密钥和独立 TOTP 密钥。Redis 密码可用 `openssl rand -hex 32` 生成。替换全部占位值，私有环境文件权限设为 0600。

- 主站 `.env` 按根目录 `.env.example` 设置，指定 `APP_PUBLIC_ORIGIN=http://localhost:8080`、`APP_HEALTH_HOST=localhost:8080`、`APP_EDGE_HOSTS=localhost`、`APP_MYSQL_USER=app_svc` 及对应密码。设置 `REVOCATION_PASSWORD`、`MAIL_KEYS=v1:<发件箱密钥>`、`MAIL_DAILY_LIMIT=500`。本机应用 Redis 使用 DB 0。没有配置 MAIL_KEYS 的开发主站仍接受注册，但不会发验证邮件。
- 首次配置时用 `install -m 600 .env.mail.example .env.mail` 创建邮件配置，替换数据库密码。文件中设置 `LOCAL_ONLY=true`、`MAIL_LIVE=false` 和 `MAIL_DSN=mail_svc:<密码>@tcp(mysql:3306)/jiaoliu`。Worker 从同一次 Compose 加载主站来源和发件箱密钥，勿在 `.env.mail` 重复设置 `APP_PUBLIC_ORIGIN` 或 `MAIL_KEYS`，否则会覆盖主站配置。默认只发给 Mailpit，宿主机直接运行可设 `MAILPIT_ADDR=127.0.0.1:1025`。
- 管理站单独读取仓库根目录的 `.env.admin`。首次配置且文件不存在时，运行 `install -m 600 .env.admin.example .env.admin`。填写已授权的 `admin_svc` 登录密码、独立的 `ADMIN_KEY` 和 `SESSION_PASSWORD`。将主站受限吊销密码填入 `REVOCATION_REDIS_URL`，将 `MAIL_KEYS`、`MAIL_DAILY_LIMIT` 与主站保持一致。不要把主站的 `.env` 整体传给管理站。保留已有 TOTP 密钥，避免导致管理员无法登录。

准备本地受信任的 `ops.localhost` 证书，保存为 `certs/admin/fullchain.pem` 和 `certs/admin/privkey.pem`。主站仍按原部署流程初始化数据库、导师数据及 AI。应用 Redis 启动时只在配置吊销密码后创建受限身份。更新吊销密码后需用 `docker compose up -d redis` 重建主站 Redis 容器，再更新管理站。启动本机服务可用以下命令。

```sh
docker compose --env-file .env --env-file .env.mail -f compose.yaml -f compose.mail.yaml --profile capture up -d --build
docker compose --env-file .env -f compose.yaml up -d --wait mysql
python3 scripts/check_admin_db.py --create
docker compose --env-file .env.admin -f compose.admin.yaml -f compose.admin.local.yaml up -d --build
```

本地新卷只初始化表。上面的脚本从 `.env.admin` 读取本地连接配置，缺少 `admin_svc` 时执行角色脚本并创建该账号。已有账号保持不变。省略 `--create` 可只检查管理表、账号和默认角色。使用系统 Docker 且需要提权时，脚本和 Compose 命令均加 `sudo`。

如果已有 `admin_svc@%` 且登录报错 1045，确认要使用本地 `.env.admin` 中的密码后，执行以下命令。该操作会更改此 MySQL 服务账号的密码，保留角色及管理站用户数据。脚本通过主站网络检查新密码及管理表读取权限。成功后重建管理服务以加载当前配置。

```sh
python3 scripts/check_admin_db.py --sync-password &&
docker compose --env-file .env.admin -f compose.admin.yaml -f compose.admin.local.yaml up -d --no-deps --force-recreate --wait admin
```

访问 [主站](http://localhost:8080)、[管理站](https://ops.localhost:8081) 和 [Mailpit](http://127.0.0.1:8025)。本机覆盖文件只让管理 API 加入已创建的 `jiaoliu-net`。正式部署叠加 `deploy/admin.yaml`，通过 `ADMIN_REDIS_URL` 连接独立的 TLS Redis，见[部署指南](../../deploy/README.md)。

## 3. 管理身份、会话与恢复

通过受控终端从标准输入传入 12 至 72 字节密码。以下示例适用于 Bash 和 zsh，使用已启动的管理容器。命令只输出一次 TOTP 种子和八枚单次恢复码，离线保管，避开日志采集和屏幕录制。

```bash
(
  printf 'Admin password (12-72 bytes): ' >&2
  IFS= read -rs admin_pass || exit 1
  printf '\n' >&2
  printf '%s\n' "$admin_pass" | docker compose --env-file .env.admin -f compose.admin.yaml -f compose.admin.local.yaml exec -T admin /usr/local/bin/jiaoliu-backend create operator owner initial-setup
)
```

| 角色 | 权限 |
|---|---|
| owner | 全部页面，可调整其他管理员角色和停用账号 |
| accounts | 精确用户查询、封禁、解封与缓存同步 |
| support | 查询用户、处理未认领或本人认领的工单、核对待审邮件 |
| ops | 查看运行数据、提前重试延迟任务、解除抑制 |
| data | 只读观测及导出已标记的修订线索 |
| audit | 按操作者、时间、目标、结果和请求 ID 查询审计 |

登录使用密码及六位动态口令，恢复码只能替代一次登录口令。口令每 30 秒刷新，同一步不能重复使用。高危操作需要下一枚动态口令和原因。会话空闲 15 分钟或累计 8 小时失效。每次请求重新核对启用状态和版本。

遗失设备时，运维核验真实身份后将开通命令中的 `create operator owner initial-setup` 改为 `recover operator owner 工单编号`。角色必须与当前账号一致。恢复会轮换密码、种子和恢复码，撤销旧会话并记审计。轮换 ADMIN_KEY 时备份旧密钥和管理库，在维护窗口为全部有效管理员逐人执行恢复。

## 4. 生产边界与邮件适配

- 两站设置 `APP_ENV=production`，关闭 `LOCAL_ONLY`。主站使用精确 HTTPS 来源，`APP_EDGE_HOSTS` 填域名，`APP_HEALTH_HOST` 与浏览器 Host 一致。管理站单独配置 `ADMIN_HOST`、`ADMIN_PUBLIC_ORIGIN` 和证书，限制在 VPN 或可信入口，保留原 Host。生产网关按实际代理地址配置可信代理。
- 配置受信任 CA 和匹配证书名的私网地址。主站 Compose 使用 `APP_MYSQL_DSN`，直接运行使用 `MYSQL_DSN`。三个 Go 服务的 MySQL DSN 都需 `?tls=true`。设置 `APP_REDIS_ADDR` 和 `REDIS_TLS=true`，为管理站设置 `ADMIN_REDIS_URL` 和 `REVOCATION_REDIS_URL` 两个独立的 `rediss://` 地址。自带明文 Redis 只供本机模拟，使用外部 TLS 会话库时可只启动管理站的 admin 和 gateway。应用 Redis 7 的吊销身份仅有 `+ping +set %W~jiaoliu:auth:invalidate:*`，其余权限默认关闭。管理站写入 6 分钟标记，应用读取后回查数据库，覆盖最长 5 分钟的状态缓存。
- 只有 Worker 持有供应商凭据。确认 MX、SPF、DKIM、DMARC 和发信额度后再启用 `MAIL_LIVE=true`，配置 `MAIL_NOTIFY`、`MAIL_SUPPORT`。使用 `MAIL_API_URL` 和 `MAIL_API_TOKEN` 对接 HTTPS 中继，或留空 API 地址并设置 `SMTP_ADDR`、`SMTP_USER`、`SMTP_PASSWORD` 使用隐式 TLS SMTP。
- HTTPS 中继需接受 Bearer 认证和 JSON 字段 `ID, From, To, ReplyTo, Subject, Body`，保留 ID 作为 Message-ID，按 Idempotency-Key 去重。2xx 表示已受理，429 和 5xx 可重试。结果不明转入 unknown，等待回执对账，禁止盲目切换供应商重发。
- 入站采用签名 Webhook。配置至少 32 字节的 `MAIL_WEBHOOK_SECRET` 后，Worker 在内网 8090 开放 `POST /receipts`，默认没有宿主端口。由可信适配器先验签供应商原始事件、验证发件人、解析纯文本和邮件头，再发送标准化事件。只信任适配器生成的 Authenticated。请求体上限 64 KiB，`X-Mail-Time` 为 Unix 秒，允许偏差 300 秒。`X-Mail-Signature` 为 HMAC-SHA256 的十六进制值，签名原文依次拼接时间字符串、英文句点和原始 JSON 字节。成功和重复回执都返回 204，503 需保留事件重试。

```json
{"Kind":"reply","MessageID":"<inbound-1@example.test>","InReplyTo":"<original@example.test>","References":[],"Address":"student@campus.test","Text":"补充说明","Authenticated":true,"AutoSubmitted":"no","Precedence":""}
```

回执事件使用 `hard_bounce`、`soft_bounce`、`complaint`、`delivered` 或 `not_sent`。MessageID 使用稳定且唯一的事件编号，InReplyTo 指向原出站 ID，Address 为原收件地址。仅明确未受理时发送 not_sent。原始 HTML 和附件不进入管理页面。未验证身份或无法唯一归并的回复进入人工队列。

## 5. 验收、监控和回退

- CI 的 [Backend integration](../../.github/workflows/backend.yml) 使用临时 MySQL、独立 Redis 和 Mailpit 权限测试。只在一次性环境设置 `OPS_DISPOSABLE=1`，串行执行 `go test -race -p 1 ./internal/mailer ./internal/ops`，测试会写入样本。浏览器闭环见 [admin/smoke.cjs](../../admin/smoke.cjs)，使用本地两站、运行中的 Worker、`TEST_MAILPIT_HTTP`、`TEST_OPERATOR`、`TEST_OPERATOR_PASSWORD` 和一次性 `TEST_OPERATOR_CODE`，安装 playwright-core 并指定 CHROME_BIN 后执行 `node admin/smoke.cjs`。仅学科目录使用固定响应。
- 概览显示两期快照规模、最近一次成功同步的向量数量与文档数、当日 v2 关键词降级占比。结构化匹配不进入分母。主站每 30 秒汇总，不记录查询词。关注心跳中断、积压时长、失败和待对账任务。Worker 对终态失败、缺少密钥、未知结果记录脱敏告警，可接入现有日志监控。
- 轮换发件箱密钥时，先让 Worker 能读新旧版本，再将写端改为 `MAIL_KEYS=v2:<新密钥>,v1:<旧密钥>`。确认旧版没有剩余密文后再移除旧密钥。数据库凭据轮换时为新登录名授予原角色，逐服务切换并确认连通后撤销旧登录名。
- 长期未验证账号只允许人工审核。核实没有实质使用后，迁移人员在同一 MySQL 会话设置 `@release_id`、`@inactive_before` 和 `@release_reason` 并执行 [release_unverified.sql](../../database/release_unverified.sql)。该脚本只处理单个符合条件的账号，禁用批量定时清理。执行失败应立即回滚。
- 暂停管理网关或 Worker 不影响主站检索和收藏。恢复后继续处理未过期任务，过期链接由用户重新申请。恢复收件时从适配器重放未成功回执。若需回滚，保留新表、审计、密钥与主站对旧特权路由的阻断，先在隔离库演练恢复。
