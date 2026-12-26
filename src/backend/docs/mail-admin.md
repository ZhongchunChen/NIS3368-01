# 邮件服务与独立管理站

三个入口分别为 [主站](../cmd/server)、[管理站](../cmd/admin) 和 [邮件 Worker](../cmd/mail-worker)。管理站与应用站使用不同的主机名。两者可分别启动，管理站直接访问私网 MySQL 和 Redis。Worker 可独立停启，主站与管理站只在各自的业务事务中入队。

## 1. 升级 MySQL 8.4

先备份 `jiaoliu` 和已有的 `jl_management`。两个库须位于同一 MySQL 实例，以便封禁与审计原子提交。先核对 `SELECT public_id FROM jiaoliu.users WHERE role=9`，为需要管理权限的人员另行开通账号。迁移会将旧管理角色降为学生并递增令牌版本。新主站同时拒绝旧角色 JWT。

本地全栈和宿主机开发环境的新卷已挂载建表脚本。已有卷或手工安装在 `schema.sql` 之后执行以下步骤。命令从源码目录（仓库内的 `src/`）运行，`migration` 是本机配置的迁移登录名。

```sh
mysql --login-path=migration < database/mail_admin.sql
mysql --login-path=migration < database/roles.sql
mysql --login-path=migration jiaoliu < database/governance.sql
mysql --login-path=migration jiaoliu < database/governance_roles.sql
```

已有数学、微电子、生物及独立排名表时，按需执行 `database/math_admin.sql`、`database/micro_admin.sql`、`database/bio_admin.sql` 与 `database/rankings_schema.sql`、`database/rankings_roles.sql`。缺少的学科显示空值。另按原流程为主站和 AI 执行学科角色脚本。`governance.sql` 可安全重复执行以完成字段枚举的滚动升级。

分别创建三个私网登录名，分配默认角色。以下语句假定登录名已经创建，请使用部署环境实际的主机限定符。检查 `SHOW GRANTS`，避免旧账号继承整个库的额外权限。

```sql
GRANT jl_api TO 'app_svc'@'%';
GRANT jl_mail TO 'mail_svc'@'%';
GRANT jl_admin TO 'admin_svc'@'%';
SET DEFAULT ROLE jl_api TO 'app_svc'@'%';
SET DEFAULT ROLE jl_mail TO 'mail_svc'@'%';
SET DEFAULT ROLE jl_admin TO 'admin_svc'@'%';
```

### 邮箱验证与校园认证

新库在 `campus_domains(domain,school)` 预置 [上海交通大学](https://net.sjtu.edu.cn/wlfw/dzyj.htm) 的 `sjtu.edu.cn`。按完整的小写域名匹配，每个子域名单独登记。已有库在更新服务前执行一次下列命令。脚本扩展两张表的邮件类型，保留已有域名映射，并根据当前映射和验证时间重新计算未删除账户的校园认证及配额等级。

```sh
sudo docker compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot' < database/email_verification.sql
sudo docker compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot' < database/roles.sql
```

注册、登录和找回密码通过 `CAPTCHA_PROVIDER` 选择人机验证方式。更改配置后重新创建 backend 容器。

- `image` 使用站内六位图片验证码。Redis 将验证码与客户端 IP 绑定，三分钟过期，验证时一次性消费。代理需正确传递客户端地址。生成和取图合计每 IP 每分钟限 30 次。
- 默认的 `recaptcha` 使用 [Google reCAPTCHA v2 复选框](https://www.google.com/recaptcha/admin/create)。填写 `RECAPTCHA_SITE_KEY` 和 `RECAPTCHA_SECRET_KEY`，将主站域名加入白名单。后端通过 www.recaptcha.net 校验令牌和访问主机名。

注册申请写入 `pending_registrations`，仅存 bcrypt 密码哈希、令牌摘要、邮箱、昵称及时间。注册邮件与申请在同一事务入队，使用保留的 user_id 0。30 分钟内确认才在 users 中创建已验证账户，同时删除申请。重新提交申请会替换旧链接，每地址间隔 60 秒，每天最多 5 封。邮件进程清除过期申请。注册申请和确认均不签发 JWT，用户随后自行登录。旧版未验证账户凭正确密码登录时触发原地址验证，确认前不签发新令牌。

昵称修改、个人配额查询及反馈工单要求已验证。普通邮箱验证后启用个人基础额度，匹配学校后获得等级 2。邮件验证仅证明确认时可以访问该邮箱。Mailpit 会捕获任何地址的邮件，仅用于隔离测试。

### 密码与登录会话

注册、修改和重置密码时，密码需为 8–30 个 Unicode 字符，数字、字母、特殊符号至少包含两类。旧密码仍可登录。超过 bcrypt 72 字节上限的密码先做 SHA-256 和 Base64 编码，再使用 bcrypt 存储并标注格式。

- 忘记密码时提交注册邮箱和 reCAPTCHA 响应，收到邮件后可在未登录状态下重置。
- 从账户页重置密码时，系统向当前邮箱发信。重置链接和换绑链接均绑定申请时的账户及 JWT 会话。请保留发起申请的标签页，在同一浏览器中打开链接。重新登录后需要重新申请。升级前发出的旧换绑链接也需重新申请。
- 两类密码重置链接均为 15 分钟有效，重新申请会替换前一封。成功后所有旧登录会话失效。

### 账户编辑与邮箱换绑

- `POST /api/v2/users/me/nickname`（开启兼容时亦支持 `/api/v1`）接收 `{"nickname":"新昵称"}`，最多 64 字符，传空字符串可清除昵称。成功返回更新后的用户资料。
- `POST /api/v2/users/me/email` 接收 `{"email":"new@example.org","currentPassword":"当前密码"}`。校验当前密码后仅向新邮箱发送确认链接。确认前原邮箱和权限不变。
- `POST /api/v2/auth/email-change/confirm` 接收 `{"token":"邮件中的一次性令牌"}`。链接 30 分钟内有效，重新申请或修改密码使旧换绑链接失效。确认后旧邮箱的验证和重置链接失效，待发旧邮件取消。新地址立即完成验证，按域名重新计算校园认证和额度等级，保留当日个人用量和已有登录。每次成功换绑后须等待 30 天才能再次换绑。申请、过期和失败均不计入冷却。
- 用户通过页脚进入 `#feedback`，导师信息勘误会携带任职编号。

## 2. 本机双站与 Mailpit

下列配置用于隔离开发环境。分别运行 `openssl rand -base64 32` 生成发件箱密钥和独立 TOTP 密钥。Redis 密码可用 `openssl rand -hex 32` 生成。替换全部占位值，私有环境文件权限设为 0600。

- 主站 `.env` 按根目录 `.env.example` 设置，指定 `APP_PUBLIC_ORIGIN=http://localhost:8080`、`APP_HEALTH_HOST=localhost:8080`、`APP_EDGE_HOSTS=localhost`、`APP_MYSQL_USER=app_svc` 及对应密码。设置 `REVOCATION_PASSWORD`、`MAIL_KEYS=v1:<发件箱密钥>`、`MAIL_DAILY_LIMIT=500`。本机应用 Redis 使用 DB 0。开发主站缺少 MAIL_KEYS 时无法注册。
- 首次配置时用 `install -m 600 .env.mail.example .env.mail` 创建邮件配置，替换数据库密码。文件中设置 `LOCAL_ONLY=true`、`MAIL_LIVE=false` 和 `MAIL_DSN=mail_svc:<密码>@tcp(mysql:3306)/jiaoliu`。Worker 从同一次 Compose 加载主站来源和发件箱密钥，勿在 `.env.mail` 重复设置 `APP_PUBLIC_ORIGIN` 或 `MAIL_KEYS`，否则会覆盖主站配置。默认只发给 Mailpit，宿主机直接运行可设 `MAILPIT_ADDR=127.0.0.1:1025`。
- 管理站单独读取源码目录（仓库内的 `src/`）的 `.env.admin`。首次配置且文件不存在时，运行 `install -m 600 .env.admin.example .env.admin`。填写已授权的 `admin_svc` 登录密码、独立的 `ADMIN_KEY` 和 `SESSION_PASSWORD`。将主站受限吊销密码填入 `REVOCATION_REDIS_URL`，将 `MAIL_KEYS`、`MAIL_DAILY_LIMIT` 与主站保持一致。不要把主站的 `.env` 整体传给管理站。保留已有 TOTP 密钥，避免导致管理员无法登录。

准备本地受信任的 `ops.localhost` 证书，保存为 `certs/admin/fullchain.pem` 和 `certs/admin/privkey.pem`。主站仍按原部署流程初始化数据库、导师数据及 AI。应用 Redis 启动时只在配置吊销密码后创建受限身份。更新吊销密码后需用 `docker compose up -d redis` 重建主站 Redis 容器，再更新管理站。启动本机服务可用以下命令。

```sh
docker compose --env-file .env --env-file .env.mail -f compose.yaml -f compose.mail.yaml --profile capture up -d --build
docker compose --env-file .env -f compose.yaml up -d --wait mysql
python3 ../scripts/check_admin_db.py --create
docker compose --env-file .env.admin -f compose.admin.yaml -f compose.admin.local.yaml up -d --build
```

本地新卷只初始化表。上面的脚本从 `.env.admin` 读取本地连接配置，缺少 `admin_svc` 时执行角色脚本并创建该账号。已有账号保持不变。省略 `--create` 可只检查管理表、账号和默认角色。使用系统 Docker 且需要提权时，脚本和 Compose 命令均加 `sudo`。

如果已有 `admin_svc@%` 且登录报错 1045，确认要使用本地 `.env.admin` 中的密码后，执行以下命令。该操作会更改此 MySQL 服务账号的密码，保留角色及管理站用户数据。脚本通过主站网络检查新密码及管理表读取权限。成功后重建管理服务以加载当前配置。

```sh
python3 ../scripts/check_admin_db.py --sync-password &&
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
| owner | 全部页面（含运行看板、数据维护五子页、管理员角色调整与停用） |
| accounts | 概览、精确用户查询、封禁、解封与缓存同步 |
| support | 概览、查询用户、处理未认领或本人认领的工单、核对待审邮件 |
| ops | 概览、运行看板（SLO/向量覆盖/采集与排名管道）、提前重试延迟邮件、解除抑制、学科排名更新与校园域名维护 |
| data | 概览及数据维护全部五子页（五维数据质量看板、异常检测与导师字段修订、修订线索闭环、学科排名发布、校园域名维护） |
| audit | 按操作者、时间、目标、结果和请求 ID 查询不可变审计日志 |

登录使用密码及六位动态口令，恢复码只能替代一次登录口令。口令每 30 秒刷新，同一步不能重复使用。高危操作需要下一枚动态口令和原因。会话空闲 15 分钟或累计 8 小时失效。每次请求重新核对启用状态和版本。

遗失设备时，运维核验真实身份后将开通命令中的 `create operator owner initial-setup` 改为 `recover operator owner 工单编号`。角色必须与当前账号一致。恢复会轮换密码、种子和恢复码，撤销旧会话并记审计。轮换 ADMIN_KEY 时备份旧密钥和管理库，在维护窗口为全部有效管理员逐人执行恢复。

### 用子域名单独测试发信

在 `.env.mail` 设置 `MAIL_NOTIFY=notify@mail.example.org` 和 `MAIL_SUPPORT=support@mail.example.org`，将 `example.org` 换成自己的域名。保留 `MAIL_LIVE=false`。验证邮件和重置邮件使用 notify，反馈回复及 Reply-To 使用 support。Mailpit 本地捕获无需 DNS。

以 [Resend SMTP](https://resend.com/docs/send-with-smtp) 为例，在服务商添加整个发件域 `mail.example.org`。以下为根域 `example.org` 下的相对记录名，采用美国东部区域和默认退信子域。实际值以[域名控制台给出的记录](https://resend.com/docs/guides/dns/cloudflare)为准。

| 类型 | 主机记录 | 值 |
| --- | --- | --- |
| MX | `send.mail` | `feedback-smtp.us-east-1.amazonses.com`，优先级 10 |
| TXT | `send.mail` | `v=spf1 include:amazonses.com ~all` |
| TXT | `resend._domainkey.mail` | 该域名专属的完整 DKIM 公钥记录 |
| TXT | `_dmarc.mail` | 可选。测试期可用 `v=DMARC1; p=none`，已有更严格策略时保留原策略 |

`send.mail` 的 MX 用于退信。要收取用户回复，另在 `mail` 上配置收件服务提供的 MX 并开通 support 邮箱或转发。无需将域名指向主站、Mailpit 或 Worker。外部设备打开验证和重置链接还需要可访问的 `APP_PUBLIC_ORIGIN`。

在根目录执行以下命令。使用私有构建代理时在 `-f compose.mail.yaml` 之后追加 `-f compose.override.yaml`。先构建新镜像，再测试本机捕获。已有 Mailpit 时可跳过启动步骤。

```sh
mail_compose() {
  sudo docker compose --env-file .env --env-file .env.mail \
    -f compose.yaml -f compose.mail.yaml --profile capture "$@"
}
mail_compose build mail-worker
mail_compose up -d --no-deps mailpit
mail_compose run --rm --no-deps -e MAIL_TEST_TO=test@example.test mail-worker test-send
```

在 [Mailpit](http://127.0.0.1:8025) 查看邮件。要让常驻进程使用新发件人，执行 `mail_compose up -d --no-deps mail-worker`。

域名验证通过后，确认 `SMTP_ADDR=smtp.resend.com:465`、`SMTP_USER=resend`、`MAIL_API_URL` 为空。将下方收件地址换成自己的真实邮箱，在 zsh 下输入仅有该域发信权限的 API Key。密钥通过标准输入传入一次性容器。

```zsh
(
  sudo -v || exit 1
  read -rs 'smtp_key?Resend API Key: ' || exit 1
  echo
  printf '%s\n' "$smtp_key" | mail_compose run --rm --no-deps -T \
    -e MAIL_LIVE=true -e MAIL_TEST_TO=you@example.org --entrypoint sh mail-worker \
    -c 'IFS= read -r SMTP_PASSWORD && export SMTP_PASSWORD && exec /usr/local/bin/jiaoliu-backend test-send'
)
```

`test-send` 只提交一封固定内容的邮件，不读取数据库或消费队列。成功表示中继已受理，请在收件箱查看投递结果及 SPF、DKIM、DMARC 验证状态。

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

- CI 的 [Backend integration](../../../.github/workflows/backend.yml) 使用临时 MySQL、独立 Redis（`noeviction`）和 Mailpit 执行受限角色集成测试，并覆盖 [admin/maintenance.test.cjs](../../admin/maintenance.test.cjs) 浏览器契约测试（五维质量看板、异常定位排查、导师冲突解决、关联工单原子关闭、校园域名维护及角色边界）。只在一次性环境设置 `OPS_DISPOSABLE=1`，串行执行 `go test -race -p 1 ./internal/mailer ./internal/ops ./internal/service ./internal/discipline`。完整双站浏览器闭环见 [admin/smoke.cjs](../../admin/smoke.cjs)。
- 运行看板（`runtime`）汇总 24h 服务可用性 SLO、5xx 错误率、延迟分桶、MySQL 连接池、分学科向量索引覆盖率、7 天语义/关键词/结构化匹配统计（结构化匹配不进入降级分母）、邮件队列、排名更新任务、工单积压与四学科采集事件。所有服务输出统一单行 JSON 日志并透传 `X-Request-ID`（含 `/receipts` Webhook）。部署前使用 `python3 ../scripts/doctor.py [--production] [--live]` 完成脱敏只读体检。
- 轮换发件箱密钥时，先让 Worker 能读新旧版本，再将写端改为 `MAIL_KEYS=v2:<新密钥>,v1:<旧密钥>`。确认旧版没有剩余密文后再移除旧密钥。数据库凭据轮换时为新登录名授予原角色，逐服务切换并确认连通后撤销旧登录名。
- 长期未验证账号只允许人工审核。核实没有实质使用后，迁移人员在同一 MySQL 会话设置 `@release_id`、`@inactive_before` 和 `@release_reason` 并执行 [release_unverified.sql](../../database/release_unverified.sql)。该脚本只处理单个符合条件的账号，禁用批量定时清理。执行失败应立即回滚。
- 暂停管理网关或 Worker 不影响主站检索和收藏。恢复后继续处理未过期任务，过期链接由用户重新申请。恢复收件时从适配器重放未成功回执。若需回滚，保留新表、审计、密钥与主站对旧特权路由的阻断，先在隔离库演练恢复。
