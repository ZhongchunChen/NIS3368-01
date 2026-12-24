# 系统邮箱与独立管理面板开发计划

2026-12-24 · 修订稿 v2 · 基线 `dev-backend@ba29e7e`。域名、端口、时限和限额均为建议值。规划覆盖**独立部署隔离、系统邮箱（验证 / 密码重置 / 双向反馈 / 退信抑制）与独立管理面板（运维观测 / 用户 / 反馈勘误 / 邮件 / 审计）**。应用站与管理站可部署到不同主机、不同顶级域名，任一站点停机时另一站点仍能独立启动。

## 1. 部署边界与最小分权（先于页面开发）

| 入口 | 对外服务 | 内部进程与凭据边界 |
|---|---|---|
| `https://a.com` | 应用静态资源及同源 `/api/v1`、`/api/v2` | 现有 Nginx → Go `cmd/server`，仅应用身份（`jl_api`） |
| `https://b.com` | 独立登录页、管理静态资源及同源 `/ops/v1` | 独立 Nginx → 新 Go `cmd/admin`，仅管理身份（`jl_admin`） |
| 无公网 HTTP 入口（默认） | 发件队列、退信抑制、反馈收件 | 新 Go `cmd/mail-worker`（`jl_mail`），唯一持有邮件服务凭据 |

- **独立构建与交付**：新增 `admin/public/`、`nginx/admin.conf` 和独立 `compose.admin.yaml`。管理站单独构建、发布、扩缩和停用；应用镜像不含管理页面或管理路由。共享 Go 模块中的领域模型与校验逻辑，三个二进制（`cmd/server`、`cmd/admin`、`cmd/mail-worker`）分别注册职责。管理站读取数据不回调应用 API。
- **同源隔离与更严管理端 CSP**：本地保留应用 `127.0.0.1:8080`，管理站使用 `127.0.0.1:8081`，浏览器联调用不同主机名与本地 TLS 验证 Cookie 隔离。生产分设域名、证书、反向代理与精确 Origin，拒绝未知 Host，无需跨站 CORS。管理端 `nginx/admin.conf` 收紧请求体上限（`1m`）并启用更严格的 CSP（**`img-src 'self'`，禁止加载外部 `https:` 图片**，避免工单内容或外链头像触发追踪像素泄露管理员 IP）。
- **迁出现有特权路径**：[应用路由](../backend/cmd/server/router.go) 现有 `POST /api/v1/admin/users/:public_id/status` 与 `GET /api/v1/users/:public_id`（`RequireSelfOrRole(..., UserRoleAdmin)`）。迁移后彻底移除 `cmd/server` 的 `adminGroup` 及跨用户查询分支（用户自查统一走 `/users/me`）；[应用网关](../nginx/nginx.conf) 增加显式阻断 `location ^~ /api/v1/admin/ { return 404; }`（不重定向），并按无文件上传现状收紧 `client_max_body_size`。清查存量 `users.role=9` 账户并降权，撤销旧特权会话，禁止后续凭 `users.role` 获得管理权限。
- **跨主机私网与细粒度访问控制**：跨主机仅通过私网加密连接访问 MySQL（**强制 TLS**）和必需的 Redis 状态，数据库与 Go 监听端口不公开。扩展 [MySQL 分权](../database/roles.sql) 为 `jl_api`、`jl_mail`、`jl_admin`；**应用 Redis 启用 Redis 7 ACL**，为 `cmd/admin` 分配专用 ACL 用户，**仅授权写 `jiaoliu:auth:*` 吊销键前缀**，无权读写 AI 配额、限流与业务缓存键。
- **独立健康检查与配置隔离**：应用仅读 `APP_PUBLIC_ORIGIN`，管理端仅读 `ADMIN_PUBLIC_ORIGIN`。邮件链接固定使用 `APP_PUBLIC_ORIGIN`，管理域名严禁出现在应用前端包、用户邮件或错误响应中。

## 2. 系统邮箱

### 2.1 地址、供应商抽象与防信誉受损

推荐使用托管邮件服务，并在 `cmd/mail-worker` 内抽象 **`MailProvider` 接口**：
- **出站（HTTPS API 优先，TLS SMTP 兜底）**：使用 `notify@a.com` 发送系统验证/密码重置邮件（`Reply-To` 指向 `support@a.com`），`support@a.com` 用于工单公开回复。上线前完成域名授权、MX、SPF、DKIM、DMARC 对齐并参照 [Google 发件人指南](https://support.google.com/mail/answer/81126?hl=zh-Hans) 抽检投递。
- **入站与退信（渐进解耦）**：与发信验证解耦实施。若托管商提供验签 Webhook，可通过受限回调适配器接收已解析的入站邮件与 Hard/Soft Bounce / Complaint 通知；若坚持 Worker 零公网入口，则使用 **IMAP 增量拉取适配器**（含 `UIDVALIDITY`/UID 游标与有界补扫）。
- **退信抑制名单（`mail_suppressions`）**：收到 Hard Bounce（5xx 地址不存在）或垃圾邮件投诉时自动写入抑制表，后续发信前校验拦截，防止反复向无效地址投递拉低发信域名信誉；支持管理员核实后记录审计并解除抑制。
- **开发与安全边界**：本地用 Mailpit 捕获出站邮件，入站与退信使用固定 MIME/Webhook 样本验收。开发与 CI 默认禁止向真实用户发信。首版不代发套磁信，不提供通用群发或任意收件人接口。

### 2.2 账号一次性动作令牌：邮箱验证、校园认证与找回密码

现有系统仅有登录后修改密码（[auth_service.go](../backend/internal/service/auth_service.go)），缺少找回密码闭环。本计划使用统一的 **`account_action_tokens`** 表按 `purpose` 承载两类高敏流程（`verify_email` / `password_reset`）：

1. **防预取与令牌安全**：令牌由加密安全随机源生成，绑定 `purpose`、用户、邮箱快照版本与有效期（验证 30 分钟、密码重置 15 分钟），表内只存摘要，重发立即作废同用途旧令牌。前端哈希路由（`#verify-email/<token>`、`#reset-password/<token>`）读取后立即清除地址栏令牌；GET 或邮件安全扫描器预取绝不消费令牌，必须由用户显式点击提交 `POST` 确认。参考 [OWASP 一次性令牌与找回密码指南](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html)。
2. **注册与邮箱验证**：注册事务原子写入账户、`account_action_tokens` 与 `mail_outbox`，发信异步执行。未验证老用户与新用户仍可登录浏览与收藏，按基础额度使用；账户页分别展示「邮箱验证」「校园邮箱认证」。`POST /api/v1/users/me/email-verification` 仅向本人登记邮箱发信，不接受外部传入地址；限流为每账户 60 秒 1 封、每日 5 封，叠加 IP 限流与全局日预算。
3. **校园邮箱认证与配额升级**：普通验证仅证明邮箱控制权；校园认证依据**经审核的学校域名清单**精确匹配（子域逐项授权，禁止凭 `.edu` 子串升级）。确认事务锁定账户并原子更新 `email_verified_at`、`is_edu_verified`、`ai_quota_tier`，复用[现有配额服务](../backend/internal/service/quota_service.go)当日已用量并刷新 v1/v2 展示。为防恶意抢注校园邮箱占坑，长期未验证且无实质使用的僵尸账号支持经审计核验释放或定期清理。
4. **找回密码（新增）**：新增 `POST /api/v1/auth/password-reset/request` 与 `POST /api/v1/auth/password-reset/confirm`。申请接口严格**防邮箱枚举**（无论邮箱是否存在均返回统一成功提示，仅对存在且未封禁账户入队，叠加邮箱/IP 限流）。确认时校验新密码强度，事务内更新 `password_hash`、消费令牌并原子递增 `token_version`，同步写通应用 Redis 吊销全部既有 JWT（复用 `UpdatePasswordAndBumpVersion`）。
5. **账号注销联动**：在现有 `DeleteAccount` 软删除并改写邮箱的事务内，同步作废该用户全部未消费令牌、取消待发 `mail_outbox` 并清除密文、匿名化历史站内工单关联，避免原邮箱重新注册后发生令牌串号或旧工单泄露。

### 2.3 用户反馈、数据勘误与双向回复

- **站内提交与导师关联**：账户页及页脚提供反馈入口。登录用户通过 `POST /api/v1/feedback` 提交类别（账号问题 / 导师信息勘误 / 功能建议等）、主题、正文与可选导师 `appointment_id`，即时返回工单号，邮件异常不丢单。已验证账户可收邮件回复，未验证账户可站内查看进度。首版不接收附件，限制正文长度与频率。
- **入站收信与线程保护**：无论采用 Webhook 还是 IMAP 增量收信，均持久化 `inbound_receipts`（Message-ID 去重），按 `In-Reply-To`/`References` 与原参与者地址归并回复，存疑转人工队列。遵循 RFC 3834 识别 `Auto-Submitted` / `Precedence: bulk` 阻断自动回复循环；退信回写投递状态并按需写入 `mail_suppressions`。外部发件人地址绝不作为账户身份凭证，不能凭邮件查询私密资料或触发账户操作；正文纯文本转义，不加载远程图片。
- **工单状态与可见性**：状态流转为「待处理 → 处理中 → 待用户回复 → 已解决」，有效新回复可重开。严格区分「内部备注」与「公开回复」，仅公开回复进入用户会话与 `mail_outbox`；收件地址由服务端依工单参与者决定。应用侧仅开放 `GET /api/v1/feedback` 与 `GET /api/v1/feedback/:id` 查询本人站内工单，严格校验 `owner_id`，隐藏内部备注与邮件头。

## 3. 管理员可视化面板

独立管理身份库与会话。首位管理员通过一次性运维命令开通，无默认密码、公开注册或应用账户自动提权。首版采用密码 + TOTP 第二因素（2FA），提供离线恢复码与经审计的人工恢复流程；生产优先限制管理站仅对 VPN 或可信入口开放。

| 页面 | 首版操作与观测能力 | 权限边界 |
|---|---|---|
| 概览与数据观测 | 待处理工单、失败/抑制邮件、队列延迟、服务健康；**四学科（CS/Math/Micro/Bio）最新可见快照日期、规模变化、AI 向量覆盖与降级率、校园域名规则摘要** | 运维/数据只读；客服仅见工单摘要 |
| 用户 | 按 `public_id` 或完整邮箱精确查找，展示脱敏邮箱、验证与校园认证状态、配额与账号状态；封禁/解封（含原因与二次确认） | 客服只读；账户管理员可封禁和解封 |
| 反馈与勘误 | 分类、认领、内部备注、公开回复、关闭/重开；**关联导师勘误工单时侧栏只读预览当前导师档案与来源**，支持标记“待数据修订”并导出结构化线索 | 客服按工单授权；查看原始联系地址单独记审计 |
| 邮件与抑制 | 查看模板类型、脱敏收件地址、失败分类、重试次数、退信状态与**抑制名单（`mail_suppressions`）** | 运维可重试合规任务、审核解封抑制项；过期令牌须用户重申 |
| 审计 | 按时间、操作者、对象、结果和 `request_id` 只读检索 | 审计只读，禁止页面修改或删除 |

- **接口与安全控制**：接口按 `/ops/v1/session`、`/overview`、`/users`、`/tickets`、`/mail-jobs`、`/suppressions`、`/audit` 分组，逐项鉴权、默认拒绝。首版不开放直接改库、任意 SQL、执行采集命令、查看密钥或代用户登录。
- **会话与 CSRF**：管理端使用独立管理 Redis 与 `__Host-admin` Cookie（`Secure; HttpOnly; SameSite=Strict; Path=/`，不设 `Domain`），不接受应用 JWT。登录后轮换会话，空闲 15 分钟、最长 8 小时，退出与撤权立即失效。写操作校验精确 Origin 与 CSRF 令牌，高危操作（封禁、解封抑制、角色变更）重新验证 2FA。参考 [OWASP 会话管理指南](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)。
- **封禁吊销与缓存容错**：封禁用户时复用 `token_version` 递增，写 MySQL 状态与 `admin_audit` 同事务；随后通过受限 Redis ACL 写通应用 Redis 吊销缓存。若应用 Redis 瞬时异常，MySQL 封禁仍生效且审计留痕，面板明确提示“缓存最迟于 5 分钟 TTL 过期，可手动触发再次同步”，避免误以为封禁失败或形成半提交死锁。
- **强审计与防泄露**：管理员读取敏感资料（如完整联系地址）、状态变更、回复、重试、解封抑制与权限变化均写入 `admin_audit`（操作者、目标、原因、时间、请求 ID、结果与状态前后快照）。禁止记录密码、令牌、完整邮件正文。管理页面一律 `Cache-Control: no-store`，退出清空内存状态。

## 4. 数据模型与可靠性

| 新增存储 | 核心字段、约束与索引 |
|---|---|
| `users`（增量） | 新增可空 `email_verified_at`，同步 Go 模型与 `/users/me` DTO；移除应用侧 `role=9` 特权依赖 |
| `account_action_tokens` | 唯一 `token_digest`，包含 `purpose`（`verify_email`/`password_reset`）、`user_id`、`email_snapshot`、`expires_at`、`consumed_at`；按 `(user_id, purpose, created_at)` 查询，按 `expires_at` 清理 |
| `mail_outbox` | 唯一业务幂等键；包含 `template_type`、`recipient_hash`、`payload_ciphertext`（**AES-256-GCM + `key_version` + AAD 绑定**）、`status`、`lease_until`、`next_attempt_at`、`attempts`、`provider_msg_id`；按 `(status, next_attempt_at, id)` 扫描 |
| `mail_suppressions` | 唯一 `email_hash`（或规范化地址），记录原因（`hard_bounce`/`complaint`）、来源回执、创建时间与解除审计字段；发信前校验拦截 |
| `feedback_tickets` / `feedback_messages` | 工单公开 ID 唯一，支持可选 `advisor_appointment_id` 与勘误标记；按 `(owner_id, updated_at)`、`(status, updated_at)` 分页；消息按 `(ticket_id, created_at)` 排序，区分来源与公开/内部可见性 |
| `mailbox_cursors` / `inbound_receipts` | 邮箱与文件夹唯一游标；收信回执按 `(provider/mailbox, external_uid_or_msgid)` 唯一防重 |
| 独立管理库 & 管理 Redis | `admin_accounts`、角色权限、2FA 密钥（加密存储）、恢复码摘要、`admin_audit`（按操作者/目标+时间索引）；管理会话存于独立 Redis 实例 |

- **事务发件箱与密文零残留**：业务写入与 `mail_outbox` 入队同事务。Worker 短事务认领租约，网络调用在事务外执行；发送前复核令牌未消费、未过期且未在抑制名单。**投递完成、取消、永久失败或过期后，Worker 及其定时清扫任务（Sweeper）立即置空 `payload_ciphertext`**，确保敏感链接密文不滞留数据库。
- **重试、对账与故障隔离**：临时网络/4xx/5xx 失败指数退避重试，永久失败停发并告警；供应商回执不明时先对账避免重复骚扰。MySQL 与 Redis 跨主机连接均强制 TLS；管理库可与业务库共用私网 MySQL 实例（独立 schema/库 + 最小分权账号）或独立实例部署。

## 5. 分阶段实施与验收

| 顺序 | 交付范围 | 通过标准 |
|---|---|---|
| 1 · 隔离入口与分权 | 双套构建、独立 `cmd/admin`、严格 CSP 网关、Redis ACL 与 `roles.sql` 分权，迁出旧管理路由 | `a.com` 与其 Go 上游访问旧管理路径均返回 404；`b.com` 不提供应用 API；应用 JWT、伪造 Host、跨站写请求与外链图片均被拦截；封禁后旧令牌即时失效且缓存故障有清晰提示 |
| 2 · 验证与找回密码 | `account_action_tokens`、`mail_outbox`（AEAD + 清扫）、`mail_suppressions`、出站 Worker、账户页验证与找回密码 | 覆盖新旧用户兼容、防预取、防邮箱枚举、并发/过期/重发、注销联动清理、校园域名精确升级、退信抑制与 Mailpit 自动化验收；v1/v2 配额展示一致 |
| 3 · 反馈与双向闭环 | 站内反馈（含导师勘误预览）、工单管理页、公开回复出站与入站收信适配（Webhook 或 IMAP） | 站内与外部回复全链路通过；拦截重复收件、伪造线程、自动回复循环、XSS 正文、越权查看与内部备注泄露 |
| 4 · 观测与上线演练 | 四学科快照/AI 降级观测面板、审计检索、告警、恢复与回退手册 | 停启管理站或 Mail Worker 不影响主站检索与收藏，恢复后可自动补投/补收；演练管理员离线恢复、数据库/密钥轮换与日志脱敏 |

先做兼容性加表与分权准备，再上线独立管理站并同步移除应用特权接口。回退时关闭管理入口或暂停 `mail-worker`，保留待处理工单、验证状态与审计记录；应用回滚版本同样严禁重新开放原 `/api/v1/admin/*` 路由。

**上线前需确定**：实际双域名与私网 TLS 方案、托管邮件服务商与日预算（及是否启用 Inbound/Bounce Webhook）、经审核的校园域名初始清单、未验证账户清理/占坑策略、管理员离线恢复责任人以及工单/审计/抑制记录的数据保留期限。以上事项不阻塞本地双域、Mailpit 模拟邮箱与自动化测试。
