# 交留安全开发与课程验收

## 数据流与安全需求

```mermaid
flowchart LR
    U[申请者] --> B[浏览器]
    B -->|检索与筛选参数| A[同源 API]
    B -->|用户选定的方向摘要或经历| A
    U -. 本页显示文件名 .-> B
    A -->|只读查询| C[(示例导师与榜单)]
    A -->|已校验文本| M[本地匹配规则与套磁信模板]
    M -->|推荐理由或纯文本草稿| A
    A -->|JSON 与安全响应头| B
```

浏览器和服务端之间是输入校验边界。联调阶段默认在本机运行，简历文件留在浏览器，申请材料由用户选定后才发往本地服务。组内接入数据库与模型提供方时，各增加一条信任边界。

| 需求 | 可验收条件 | 当前状态 |
|---|---|---|
| SR-01 最小化申请材料 | 匹配只接收研究方向、摘要与结构化偏好。草稿只接收任职 ID、经历、模板编号。附件、联系方式等额外字段不能进入接口。 | 已取消浏览器文件上传；适配器严格按字段白名单组装，Go 与 Pydantic 服务端拒绝未知字段；AI 调用前自动执行 PII 脱敏。用例 S05、I01。 |
| SR-02 校验数据与响应 | 筛选枚举、文本长度、媒体类型和正文体积在服务端校验。展示导师字段、工单与草稿时按文本转义。 | 已有字段白名单、长度与 16 KiB 上限，主站与管理端全量 HTML 转义，双网关强制 CSP/nosniff/DENY/no-store。用例 S04、S06–S08、S11、I02 及 `admin/maintenance.test.cjs`。 |
| SR-03 保护服务可用性 | 超过生成/认证频率阈值返回 429，窗口结束后可继续；错误响应带稳定错误码与 `X-Request-ID`。 | 已实现 Redis 滑窗限流、每日 AI 配额及降级退还、AI 并发信号量与分层超时控制。用例 S10 及 Go 并发测试。 |
| SR-04 限制请求来源与公开内容 | 仅允许配置 Host 与同源写请求；公开详情仅返回白名单字段，隐藏管理审计与原始档案。 | 已实现 Host/Origin 校验、MySQL 最小权限角色（`jl_api`/`jl_ai` 列级授权）与静态资源白名单。用例 S01–S03、S09、S12。 |
| SR-05 保护账号、治理与审计 | 登录用户只能访问本人资料与反馈；管理操作强制独立 VPN HTTPS 站点、密码 + TOTP 认证、角色 RBAC 与不可变审计。 | 已完成 JWT + Redis `noeviction` 单调吊销、reCAPTCHA v2、30 天换绑冷却、管理站 6 角色 RBAC、只追加 `advisor_revisions` 与 `admin_audit`，通过 `OPS_DISPOSABLE=1` 受限角色集成验收。 |

## 滥用用例与 STRIDE 威胁

| 威胁 | STRIDE | 场景与对策 | 代码或验收位置 |
|---|---|---|---|
| T-01 | S 仿冒 | 非同源页面或伪造代理触发写请求；未验证账号冒充校内身份。强制 Host/Origin、单 IP `TRUSTED_PROXIES`、reCAPTCHA v2、邮箱确认令牌与 `campus_domains` 精确域名匹配。 | `backend/internal/middleware/`、`auth_handler.go`、`router.go`；S01–S03 及 Go 认证集成测试已通过。 |
| T-02 | T 篡改 | 客户端传入任意排序键或 SQL 注入参数。所有查询参数枚举白名单、GORM 参数化查询，管理端修订执行 `ValidEdit` 与 HTTPS URL 净化。 | `backend/internal/handler/params.go`、`discipline/revisions.go`；S08 与 Go 集成测试已通过。 |
| T-03 | T 篡改 | 导师资料、反馈内容或模型输出含脚本标签。主站与管理端统一转义，双网关强制 CSP 禁止内联脚本与外域加载。 | `frontend/public/app.js`、`admin/public/admin.js`、`nginx/*.conf`；I02、S11 与 `admin/maintenance.test.cjs` 已通过。 |
| T-04 | R 抵赖 | 导师修订、榜单发布、封禁或校园域名变更不可追查。所有管理高危写操作强制二次 TOTP 与操作原因，原子写入只追加 `advisor_revisions` 与 `jl_management.admin_audit` 并关联 `X-Request-ID`。 | `backend/internal/ops/`、`database/governance*.sql`；`TestGovernanceRestrictedRoles` 已通过。 |
| T-05 | I 信息泄露 | 用户敏感信息进入 AI 模型、日志或部署体检输出。AI 侧执行 `pii_redactor`；日志仅记路由模板与脱敏计数；`doctor.py` 与 `calibrate.py` 内置防密钥/PII 泄漏守卫。 | `ai/app/services/pii_redactor.py`、`scripts/doctor.py`、`backend/evaluation/calibrate.py`；对应单测已通过。 |
| T-06 | I 信息泄露 | 公开接口返回后台管理字段或服务文件。DTO 严格白名单映射、Nginx 静态路径白名单、`jl_api`/`jl_ai` 列级最小权限隔离。 | `model/advisor_dto.go`、`nginx/nginx.conf`、`database/governance_roles.sql`；S09、S12 及 CI `jl_ai` 权限测试已通过。 |
| T-07 | D 拒绝服务 | 恶意高频匹配/起草或大包耗尽资源。Nginx 边缘限体、Go 16 KiB 严格解码、Redis 滑窗限流、每日配额与 `AI_MAX_IN_FLIGHT` 并发上限。 | `middleware/rate_limit.go`、`service/ai_client.go`、`quota_service.go`；S07、S10 与压测已通过。 |
| T-08 | E 权限提升 | 普通用户访问他人反馈或管理接口；数据管理员篡改用户状态。对象级 `owner_id` 校验、主站阻断 `/api/v1/admin/`、独立管理站点 6 角色矩阵与 MySQL 分角色授权。 | `handler/account_actions.go`、`internal/ops/auth.go`、`database/*roles.sql`；CI 受限角色集成测试已通过。 |
| T-09 | T 篡改 | 外部简历、论文或网页文本实施提示词注入。AI 侧执行 `prompt_guard` 隔离数据与指令、限制纯文本输出模式并由用户最终编辑确认。 | `ai/app/services/prompt_guard.py`、`draft_pipeline.py`；AI 62 项 `pytest` 已通过。 |

## 可用于答辩的证据链

**MU-01 最小化个人资料提交**。在我的收藏填写经历并确认名单。I01 检查 CS 草稿仅提交导师 ID、经历和模板变体。S05 检查本地接口拒绝额外的联系方式字段。

I02 验证目录请求失败时转义错误文本，并确认重试只调用新版目录。浏览器测试验证含尖括号的经历以文本显示在草稿编辑器中。S11 检查响应头。

## 当前测试与正式课程验收

已运行 22 个功能检查、12 个安全检查及 4 个界面与适配层联调检查，另通过本机 HTTP 首页和草稿接口冒烟验证。检查见 [`test.cjs`](../../frontend/test.cjs)。其中界面联调为事件与渲染模拟，ZAP 扫描及正式环境的浏览器测试单独记录。

课程模板的认证、权限、组织、公告、请假五个模块仍以教师确认的验收口径为准。正式版应补账号及对象级授权测试、入库与榜单修改审计、数据库输入处理和正式部署配置。如果组内使用 Django/Python，按课程模板在最终后端执行 Bandit 和 `check --deploy`。ZAP 在授权的课程测试环境用虚构申请资料走正常页面流程，保留告警、修复与复测证据。

## v2 回归

用隔离的回环网关和三个研究 robotics 的合成导师，关闭外部 AI 后运行 `JL_TEST_URL=http://127.0.0.1:29863 CHROME_BIN=/path/to/chrome node frontend/v2-smoke.cjs`。需可加载 playwright-core。仅向临时环境提交合成经历。验证双入口、排序、免费重排、勾选去重、逐封生成及移动端溢出。身份切换时中止请求、清空草稿和选择。收藏分组按浏览器本地账号区分，共用设备的本机存储不提供加密或访问控制。
