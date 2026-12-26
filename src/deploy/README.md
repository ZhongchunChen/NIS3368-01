# 交留生产部署指南 · 从空库上线

试运行数据可以丢弃，建议直接新建生产实例，重新采集导师数据。旧用户、管理员、会话、邮件队列、向量和调度记录都不迁移。先关停旧发信和调度，验收后再释放旧资源。下面的命令不会删除旧数据库。

本方案以一台 Linux 应用机、一个私网 MySQL 8.4 实例和两个独立的 Redis 7 TLS 实例为例。数据库和 Redis 需自行准备，可以自建。主站 Nginx 直接提供 HTTPS，管理站只绑定 VPN 网卡。发信使用已有 SMTP 供应商。没有 VPN 网卡时先准备内网管理入口，勿将管理站绑定到所有地址。

| 入口 | 流量去向 |
| --- | --- |
| www.example.org 的 443 | 主站 Nginx → 静态文件、Go API → AI、MySQL、应用 Redis |
| ops.example.org 的 443 | VPN → 管理网关 → 管理 API → 同一 MySQL、独立会话 Redis、受限吊销账号 |
| 邮件 Worker | 从 MySQL 发件箱取任务，连接供应商。默认无入站端口 |
| data-update | 访问外部数据源，校验后写入四科快照 |

**不要直接执行裸 `docker compose up`。** 基础配置会启动开发数据库，默认 Redis 没有 TLS，生产 Go 进程会拒绝连接。下文显式指定文件，也会跳过本机可能存在的代理覆盖配置。生产主站从 `compose.app.yaml` 加载公共服务，不加载本地 `compose.yaml` 或内置数据库，固定主站网关地址，供后端识别可信代理。

## 1. 准备主机

使用 Bash、Python 3、OpenSSL、MySQL 8.4 客户端、Docker Engine 和 Compose v2 插件（本次用 2.40.3 检查）。以下命令在源码目录（仓库内的 `src/`）、具备 Docker 及配置目录权限的运维终端执行。设置系统时间同步，确保容器能解析私网域名。采集容器默认内存上限 4 GiB，给 AI、系统和构建留额外空间。监控磁盘用量，首次全量采集宜在持久终端内运行。

```bash
git rev-parse HEAD
git status --short
docker compose version
docker compose ls
docker ps -a --format '{{.Names}} {{.Ports}}'
ip -br address
ip route
```

早期版本的同机旧栈有固定的 `jiaoliu-*` 容器名。先核对项目名及其服务，用原项目的文件和参数执行 `down`，保留卷。新项目名使用 `jl-prod` 和 `jl-ops`，先确认没有同名旧项目或旧卷。确认 Docker 子网 `172.29.86.0/24` 无冲突，若调整，须同步修改 [app.yaml](app.yaml) 的子网、地址池、网关容器 IP 和 TRUSTED_PROXIES。防火墙仅放行主站 443、VPN 内管理 443 和必要的运维访问。示例不监听公网 80。

```bash
umask 077
install -d -m 700 /etc/jiaoliu /etc/jiaoliu/web /etc/jiaoliu/admin
# 只在首次安装时复制，升级时保留原凭据
install -m 600 deploy/app.env.example /etc/jiaoliu/app.env
install -m 600 deploy/admin.env.example /etc/jiaoliu/admin.env
```

- 将两站证书链和私钥分别放入 web、admin 目录，每个目录包含 `fullchain.pem`、`privkey.pem`。使用完整文件，避免挂载目录内的软链接指向容器外。私钥权限 0600。
- 在 `/etc/jiaoliu/ca.pem` 放入签发 MySQL 和 Redis 证书的受信 CA 公钥证书集合，权限 0644。容器连接使用证书覆盖的 DNS 名。不要放入 CA 私钥。
- [HTTPS 配置](https.conf) 只挂载到生产网关。AI 与采集镜像直接读取 MYSQL_SSL_CA，校验 MySQL 证书和主机名。

## 2. 初始化全新 MySQL

准备有建库、建角色、建用户和授权权限的迁移账号。使用 `mysql_config_editor set --login-path=jl-init --host=db.internal.example.org --user=migration --password` 保存连接，替换实际主机和账号。客户端也需要能访问私网。先确认目标确实是新实例。

```bash
jlmysql() {
  mysql --login-path=jl-init --ssl-mode=VERIFY_IDENTITY --ssl-ca=/etc/jiaoliu/ca.pem \
    --default-character-set=utf8mb4 "$@"
}
jlmysql -e "SELECT @@hostname,@@server_uuid,VERSION(); SHOW DATABASES;"
```

如果已存在 jiaoliu 或 jl_management，先核实用途。以下流程假定两库都不存在。部分学科脚本没有 USE，必须指定目标库。独立排名脚本按当前发布包是否包含该模块加载。

```bash
(
  set -eu
  jlmysql < database/schema.sql
  for name in math_schema micro_schema bio_schema mail_admin roles \
              math_roles micro_roles bio_roles math_admin micro_admin bio_admin \
              governance governance_roles; do
    jlmysql jiaoliu < "database/$name.sql"
  done
  if test -f database/rankings_schema.sql; then
    jlmysql jiaoliu < database/rankings_schema.sql
    jlmysql jiaoliu < database/rankings_roles.sql
  fi
  jlmysql -e 'SHOW TABLES FROM jiaoliu; SHOW TABLES FROM jl_management;'
)
```

任一步失败先查看错误，修复后再继续。无需导入 mock、历史迁移全集或旧用户。建表不会自动生成导师、榜单版本或管理员。

用 `jlmysql` 进入交互终端。将下面的示例来源 IP 换成数据库实际看到的应用机出口 IP，五个密码分别使用 `openssl rand -hex 32` 生成。只在首次初始化执行，避免将明文密码存入版本库或共享记录。

```sql
CREATE USER 'app_svc'@'10.0.0.10' IDENTIFIED BY '<APP_PASS>' REQUIRE SSL;
CREATE USER 'ai_svc'@'10.0.0.10' IDENTIFIED BY '<AI_PASS>' REQUIRE SSL;
CREATE USER 'import_svc'@'10.0.0.10' IDENTIFIED BY '<IMPORT_PASS>' REQUIRE SSL;
CREATE USER 'mail_svc'@'10.0.0.10' IDENTIFIED BY '<MAIL_PASS>' REQUIRE SSL;
CREATE USER 'admin_svc'@'10.0.0.10' IDENTIFIED BY '<ADMIN_PASS>' REQUIRE SSL;

GRANT jl_api TO 'app_svc'@'10.0.0.10';
GRANT jl_ai TO 'ai_svc'@'10.0.0.10';
GRANT jl_import,jl_math_import,jl_micro_import,jl_bio_import TO 'import_svc'@'10.0.0.10';
GRANT jl_mail TO 'mail_svc'@'10.0.0.10';
GRANT jl_admin TO 'admin_svc'@'10.0.0.10';
SET DEFAULT ROLE ALL TO 'app_svc'@'10.0.0.10','ai_svc'@'10.0.0.10',
  'import_svc'@'10.0.0.10','mail_svc'@'10.0.0.10','admin_svc'@'10.0.0.10';
```

管理库和应用库必须在同一实例。高校邮箱白名单 `jiaoliu.campus_domains` 预置上海交通大学的 `sjtu.edu.cn`。已有库在更新服务前执行 [email_verification.sql](../database/email_verification.sql)，升级邮件类型并回填认证状态。审核后按完整小写域名登记 domain 和 school，子域名单独登记。未登记的邮箱仍可验证，但不会因此获得高校额度。

## 3. 填写生产配置

编辑上面复制的 [app.env](app.env.example) 和 [admin.env](admin.env.example)。替换所有示例 IP、域名、尖括号及必要空值。使用干净的 Shell，避免已有同名环境变量覆盖文件。含特殊字符的供应商密码按 Compose env 文件规则用单引号包裹。

| 配置 | 填写方式 |
| --- | --- |
| WEB_IP、VPN_IP | 本机两个不同的接口地址。云主机有公网 NAT 时 WEB_IP 填本机对应内网地址。管理域名只在 VPN 内解析 |
| APP_EDGE_HOSTS、APP_HEALTH_HOST、ALLOWED_HOSTS | 三项填同一个主站域名。APP_PUBLIC_ORIGIN 和 ALLOWED_ORIGINS 填含 https 的完整来源，末尾不加斜杠。管理站同理 |
| DB_HOST、三个 DSN、两个 Python 账号 | 全部指向同一个 MySQL 的 3306。DSN 保留 tls=true，AI 和采集密码对应上一步的 AI_PASS、IMPORT_PASS |
| JWT_SECRET、INTERNAL_API_TOKEN | 各自独立生成一次 32 字节随机值并用十六进制表示。内部令牌由 Compose 分给 Go 与 AI |
| MAIL_KEYS、ADMIN_KEY | 分别运行一次 `openssl rand -base64 32`。两个文件的 MAIL_KEYS 填相同的 `v1:生成值`，ADMIN_KEY 单独填第二个值，无前缀。密钥离线备份 |
| APP_REDIS_ADDR、REDIS_PASSWORD | 应用 Redis 的 TLS 地址及默认用户密码，DB 0，配置持久化和 noeviction。独立于管理会话实例 |
| ADMIN_REDIS_URL | 独立会话 Redis 的 rediss 地址，包含访问密码。建议用十六进制避免 URL 转义 |
| REVOCATION_REDIS_URL | 指向应用 Redis 的 DB 0。账号是下面的 jl_revoke，只把该账号的密码交给管理站 |

在应用 Redis 的受控管理终端执行下列 ACL 命令，将占位符整体替换为独立随机密码，保留首字符 `>`。通过实例的 ACL 文件或托管平台持久化并核对重启后仍有效。

```text
ACL SETUSER jl_revoke reset on >REVOKE_PASS %W~jiaoliu:auth:invalidate:* +ping +set
ACL GETUSER jl_revoke
```

**人机验证**。在主站环境文件设置 `CAPTCHA_PROVIDER=image` 可使用依赖 Redis 的站内一次性图片验证码。默认的 `recaptcha` 模式需要 `RECAPTCHA_SITE_KEY` 和 `RECAPTCHA_SECRET_KEY`，将站点主机名加入 Google 控制台，确保后端可访问 www.recaptcha.net。详见[账户部署说明](../backend/docs/mail-admin.md)。

**邮件**。样例开启真实投递。先完成发件域验证、SPF、DKIM、DMARC、支持邮箱收件和配额配置。填通知地址、支持地址及隐式 TLS SMTP 凭据，示例使用 465。先用受控收件人验收。没有发信服务时先不启动 Worker，也不要开放注册。生产模式下关闭 MAIL_LIVE 会导致 Worker 退出。收件、退信和投诉需要另外接入可信适配器，按[回执协议](../backend/docs/mail-admin.md#4-生产边界与邮件适配)配置 MAIL_WEBHOOK_SECRET 和内网 POST /receipts。仅配 SMTP 不会自动收取用户回信。需要模拟投递时另用隔离的开发栈和 Mailpit。

**AI 与采集**。按需配置 OPENALEX_API_KEY、S2_API_KEY。样例暂关向量同步，允许先验收基础检索。启用时分别填写对话和嵌入服务的 URL、密钥、模型，确认预算后开启 VECTOR_SYNC_ENABLED 以及所需的 CS、MATH、MICRO、BIO 各自的 `*_VECTOR_SYNC_ENABLED`。仅 CS 的学科开关默认开启。

## 4. 构建和首次采集

升级已有部署时也要更新脚本中的主站入口，旧的 `-f compose.yaml` 会带入本地数据库和端口映射。

在同一 Bash 会话定义两个函数。新开终端时重新定义。不要在共享日志中打印完整 `config`，其中包含展开的凭据。

```bash
jlapp() {
  docker compose -p jl-prod --env-file /etc/jiaoliu/app.env \
    -f compose.app.yaml -f compose.mail.yaml -f deploy/app.yaml "$@"
}
jlops() {
  docker compose -p jl-ops --env-file /etc/jiaoliu/admin.env \
    -f compose.admin.yaml -f deploy/admin.yaml "$@"
}
jlapp config -q && jlops config -q
python3 ../scripts/doctor.py --production --strict
jlapp config --services
jlops config --services
jlapp build
jlops build
```

应分别显示 backend、nginx、ai、mail-worker、data-update 和 admin、gateway。若列出 mysql、redis、sessions 或 mailpit，请核对文件顺序和 COMPOSE_PROFILES。确认每步成功再继续。

排名导入器随采集镜像构建。先检查命令入口，再用采集账号测试数据库连接和默认角色，避免跑完整轮采集才发现授权问题。

```bash
jlapp run --rm --no-deps data-update --help
jlapp run --rm --no-deps --entrypoint python data-update -c '
import subprocess
from data_update.jobs import mysql
cmd, env = mysql("cs")
subprocess.run([*cmd, "jiaoliu", "-e", "SELECT CURRENT_ROLE(), @@hostname"], env=env, check=True)'
jlapp run --rm --no-deps data-update run --all
```

初次全量需要访问多个外部数据源。命令非零退出时查看具体失败学科，已成功的学科会保留。若已完成采集、仅写库失败，修复后用 `jlapp run --rm --no-deps data-update sync math` 重试。采集本身失败则用 `run math` 重采。可替换为 cs、microelectronics、bio。不要同时运行手工任务和调度。详见[各科质检规则](../data_update/README.md#docker-四学科统一更新)。

```bash
jlmysql jiaoliu <<'SQL'
SELECT 'cs' subject, MAX(snapshot_date) latest, COUNT(*) batches FROM faculty_snapshots
UNION ALL SELECT 'math', MAX(observed_on), COUNT(*) FROM math_snapshots
UNION ALL SELECT 'micro', MAX(observed_on), COUNT(*) FROM micro_snapshots
UNION ALL SELECT 'bio', MAX(observed_on), COUNT(*) FROM bio_snapshots;
SELECT COUNT(*) FROM faculty WHERE snapshot_date=(SELECT MAX(snapshot_date) FROM faculty_snapshots);
SQL
```

核对预期上线学科的日期、批次、导师覆盖和质量报告。若发布包包含独立排名模块，另查 `SELECT provider,discipline_id,edition_year,status,row_count FROM jiaoliu.ranking_releases;`。空表表示未导入，staged 表示待审核。四科采集完成不代表独立榜单已发布。

若 `--help` 列出 rankings-run，可单独导入已获授权的排名 CSV。下例年份和路径按实际文件修改。先核对输出的版本 ID、来源、条目数、学校映射与变动，再决定是否执行最后一行。管理面板提交的任务可用 `jlapp run --rm --no-deps data-update rankings-poll` 单次检查，常规四科调度不代替排名任务处理。

```bash
jlapp run --rm --no-deps -v /srv/import/cs.csv:/input.csv:ro data-update \
  rankings-run --provider usnews_grad --discipline cs --year 2026 --csv /input.csv
jlmysql jiaoliu -e "SELECT release_id,provider,discipline_id,edition_year,row_count,diff_summary FROM ranking_releases WHERE status='staged';"
# 人工审核通过后，替换版本 ID
jlapp run --rm --no-deps data-update rankings-publish --release '<release_id>'
```

## 5. 分步启动

保持公网入口受限至验收完成。下面的域名替换成实际值。若任何服务重启或探活失败，先查看对应日志。

```bash
jlapp up -d --wait backend ai
jlapp exec -T backend wget -qO- --header='Host: www.example.org' http://127.0.0.1:8080/readyz
jlops up -d --wait admin
jlops up -d gateway
jlops exec -T gateway nginx -t
```

首次开通 owner，使用 12 至 72 字节的独立密码。将输出的 TOTP 种子录入认证器，八枚恢复码离线保存。该命令仅在受控终端执行一次。

```bash
(
  printf 'Admin password (12-72 bytes): ' >&2
  IFS= read -rs admin_pass || exit 1
  printf '\n' >&2
  printf '%s\n' "$admin_pass" | jlops exec -T admin /usr/local/bin/jiaoliu-backend create operator owner initial-setup
)
```

确认发信配置完成后再运行以下命令。Worker 启动就会处理待发任务。

```bash
jlapp up -d mail-worker
jlapp up -d --wait nginx
jlapp exec -T nginx nginx -t
jlapp ps
jlops ps
jlapp logs --tail=60 backend ai mail-worker
jlops logs --tail=60 admin gateway
```

## 6. 验收和切流

DNS 未切换时，可在 curl 后加 `--resolve www.example.org:443:实际入口IP`，保留域名和证书验证。管理站测试从 VPN 客户端执行。

```bash
python3 ../scripts/doctor.py --production --live
curl -fsS https://www.example.org/healthz
curl -fsS https://www.example.org/api/v2/health
curl -fsS https://www.example.org/api/v2/disciplines
curl -sS -o /dev/null -w '%{http_code}\n' https://www.example.org/api/v1/health
curl -sS -o /dev/null -w '%{http_code}\n' https://www.example.org/api/v1/admin/test
curl -fsS -o /dev/null https://ops.example.org/
curl -sS -o /dev/null -w '%{http_code}\n' https://ops.example.org/ops/v1/session
```

- 主站存活、快照日期和学科目录符合预期；生产默认 `LEGACY_API_ENABLED=false` 时 `/api/v1/*` 与旧管理路径均返回 404。逐科查看导师列表、详情和收藏。管理站首页仅 VPN 可达，未登录查询会话返回 401。
- 用自有测试邮箱注册，检查验证链接域名、验证后的额度、重置密码和旧令牌失效。提交反馈，管理员用密码与 TOTP 登录，确认内部备注不会发送，公开回复到达。若已接回执，核对退信和用户回信归档。
- 用测试账号检查封禁、解封和审计。若吊销失败，检查两端是否连接相同应用 Redis、DB 0、jl_revoke 的 ACL 和证书。
- 已配置向量服务时，可运行 `jlapp exec -T ai python -m worker.sync_vectors --trigger-api`。检查管理面板各学科向量数、同步时间及关键词降级占比。仅健康检查通过无法证明向量检索有效。

通过后启动唯一的定时采集实例，切换主站 DNS 和放行主站流量。

```bash
jlapp up -d data-update
jlapp logs --tail=40 data-update
```

默认北京时间 23:59 调度，CS 每日，其余三科每七日。持续关注数据更新、Redis 内存、磁盘、证书到期、邮件积压、失败和 unknown 状态。结果不明的邮件先向供应商对账。

## 7. 升级、备份和回退

1. 从接收真实用户起，定期一致性备份 jiaoliu 与 jl_management，异地保管密钥，演练恢复。保留采集卷、发布版本、两份环境文件和证书配置。向量重建会产生模型费用。密钥轮换和管理员恢复见[运维手册](../backend/docs/mail-admin.md)。
2. 升级前停调度，检查新版本 SQL。主站静态文件直接挂载，避免在运行目录直接切分支。准备新的发布目录，重新运行配置检查和构建，按第 5 节顺序使用 `up -d --force-recreate` 重建各服务，跳过创建 owner。确认证书续期后分别运行 `jlapp exec nginx nginx -s reload` 和 `jlops exec gateway nginx -s reload`。
3. 故障时可单独执行 `jlapp stop mail-worker data-update` 或 `jlops stop gateway`。回退应用使用上一版代码、对应镜像和兼容配置。若数据库结构不兼容，先停写并在隔离实例验证恢复。不要把正式用户切回试运行库。
4. 新部署稳定后，按原项目名逐个核对试运行卷、外部数据库及缓存的归属，再释放旧资源。避免全局清理 Docker 卷。旧发件箱和旧调度任务不要重新启动。
