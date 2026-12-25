# 交留联调 API 约定

导师目录、浏览、个性化匹配、重排、套磁信起草、账号认证、个人配额与意见反馈已全部统一收敛至 `/api/v2`。成功响应使用 `{"data": ...}`，失败响应使用 `{"error":{"code":"…","message":"…"}}`，全链路响应头携带 `X-Request-ID`。浏览器通过 [`frontend/public/api-client.js`](../../frontend/public/api-client.js) 访问；仅在显式开启 `LEGACY_API_ENABLED=true` 时保留 `/api/v1` 回退并附带 `Deprecation: true` 与 `Link: </api/v2/...>; rel="successor-version"` 响应头。

## 账户与邮箱（`/api/v2`）

登录、注册和找回密码表单通过 `GET /api/v2/auth/recaptcha` 获取公开站点密钥，将 reCAPTCHA v2 响应放入请求体的 `captcha` 字段。注册接口仅返回 `{pending:true}`。注册邮件中的 `#register-email/<token>` 由用户主动确认后调用 `POST /api/v2/auth/register/confirm`，成功后手动登录。旧版账户仍可通过 `#verify-email/<token>` 验证原地址。

注册、邮箱验证、换绑及密码重置均在独立页面确认，页面读取邮件令牌后立即清除地址栏中的令牌。刷新后请重新打开邮件链接。

忘记密码通过 `#forgot-password` 申请，邮件链接为 `#reset-password/<token>`。账户页主动重置的邮件链接为 `#account-reset/<token>`。该流程与换绑都要求确认请求携带原会话的 Bearer 令牌。

换绑链接 `#change-email/<token>` 调用 `POST /api/v2/auth/email-change/confirm`。确认前原邮箱及校园认证保持有效，成功后同步更新学校、额度等级和账户资料，保留现有会话。成功换绑间隔至少 30 天；处于冷却期时，`GET /api/v2/users/me` 返回 `emailChangeAvailableAt`（RFC3339），前端据此禁用换绑入口。

## v1 联调服务兼容接口（可选开启 `LEGACY_API_ENABLED`）

以下表格中的路径以 `/api/v1` 为前缀（生产环境默认关闭）。开启兼容时，所有已迁移接口均输出 `Deprecation: true` 与 `Link: </api/v2/...>; rel="successor-version"` 迁移头。

| 方法和路径 | 输入 | 成功时的 `data` |
|---|---|---|
| `GET /health` | 无 | `{status, mode}` |
| `GET /filters` | 无 | `schools`、`colleges`、`majors`、`fields`、`regions` 为字符串数组。另含 `periods: {id,label}[]`、`dataset`、`snapshotDate`。 |
| `GET /advisors` | `q`，`school`，`college`，可重复提交 `major` 或 `id`，以及 `sort`、`page` | `{items: Advisor[], total, page, pageSize}` |
| `GET /advisors/{id}` | 导师 ID | `Advisor` |
| `GET /rankings` | `field`、`region`、`period`、`sort`、`order`、`page` | `{items, total, page, pageSize, period, dataset}`。每条为 `Advisor` 加 `rank`、`rankScore`。 |
| `POST /matches` | `{"direction":"模型压缩","summary":"研究低成本推理"}` | `{items, mode}`。每条为 `{advisor, level, reason, evidence}` |
| `POST /drafts` | `{"advisorId":"daniel","experience":"My research project…","variant":1}` | `{advisorId, subject, body, mode}` |

导师目录的 `sort` 可选 `relevance`、`citations`、`publications`、`name`。榜单的 `period` 可选 `all` 和 `recent`，年份由筛选字典返回。页码从 1 开始，每页最多 30 条。院校、学院、专业、领域和地区采用筛选字典的值。

## 前端使用的对象

| 对象 | 字段约定 |
|---|---|
| `Advisor` | 字符串 `id`、`name`、`initials`、`school`、`college`、`region`、`directions`、`academicField`、`paper`。字符串数组 `majors`。`publications`、`citations`、`paperYear` 可为数字或 `null`。布尔 `hasProfile`。接入快照时包括校方个人页 `officialProfile`、头像 `portraitUrl`、论文 `papers`、招生公告 `admissions` 以及引用观测日 `citationObservedAt`。 |
| 排名项 | `rank` 为名次，缺失论文数时为 `null`。示例榜单使用 `rankScore`，快照榜单按 DBLP 论文数计算，`rankScore` 为 `null`。个人匹配程度来自独立的匹配接口。 |
| 匹配项 | `advisor` 为 `Advisor`，`level` 为 `related` 或 `limited`，`reason` 为可显示的纯文本，`evidence` 为 `{title, year}[]`。 |
| 草稿 | `subject` 和 `body` 均为纯文本。前端打开可编辑表单，并允许复制。`variant` 为 1 或 2，控制示例模板。 |

`q` 最长 120 字符。`direction` 最长 200 字符，`summary` 和 `experience` 各最长 4000 字符。匹配至少提交研究方向或摘要中的一项。当前版本在浏览器内显示可选简历的文件名，接口只接收用户输入的研究方向、摘要或经历。匹配请求和草稿请求各自独立，契合程度由界面用于提示。

## 错误响应与替换点

| 状态码 | 典型响应 |
|---|---|
| 400 | 字段、查询值或 JSON 格式不合法 |
| 403 | 本地联调的 Host 或生成请求的 Origin 校验失败 |
| 404 | 导师或路径不存在 |
| 405 | 请求方法与路由不符 |
| 413 | 请求正文超过 16 KiB |
| 415 | 写入请求正文的媒体类型不是 JSON |
| 429 | 同一来源地址触发生成接口限流 |
| 500 | 服务暂时不可用 |

前端请求适配层集中处理路径、查询参数、JSON 解析、10 秒超时和错误提示。正式服务若采用不同数据结构，可把响应映射为本页的对象。更换为向量检索时，保留 `level`、`reason` 和 `evidence`。更换为模型生成时，保留纯文本 `subject` 和 `body`，由后端控制模型调用与输出限制。

### 和上游快照的字段对应

| 上游字段 | 适配结果 |
|---|---|
| `faculty.jsonl.id`、`school_key` 和总清单的 `schools[].school` | 导师 ID、院校筛选与院校名。ID 沿用上游「学校 × 任职人员」口径。 |
| `official_profile`、`portrait.url` | 校方主页和头像链接。 |
| `official_topics`、`research_statements`、`recent_topic_evidence` | 导师方向、查询内容与关键词匹配的证据。 |
| `publications_YYYY_YYYY.jsonl` | 按导师与 `dblp_key` 去重计数，映射论文时间范围和近期论文列表。 |
| `google_scholar.total_citations`、`observed_at` | 全时段引用量和观测日期。 |
| `admissions.verified_notices` | 招生公告、年份口径和名额上下限。 |

## 快照目录与匹配 v2

`GET /api/v2/disciplines` 返回 releaseId、snapshotDate、firstYear、lastYear 和学科目录。releaseId 是目录内容摘要，数据直接来自最新业务快照。没有可用快照时返回 503 和 `no_snapshot`。所有学科均不可用且发生读取或校验错误时返回 503 和 `service_unavailable`。页面分别提示暂无数据或加载失败，并提供重试。导航固定为导师信息和我的收藏。详情与列表中的 appointmentId 在 CS 为 cs__ 加原导师 ID。

- `GET /api/v2/advisors` 支持多值 discipline、school、field、id，以及 q、period（all/recent）、sort（rank/name/publications/citations）、order（asc/desc）、page、page_size（1 到 50）。结果按任职封装 advisor。详情路径为 /api/v2/advisors/{appointmentId}。
- `GET /api/v2/usage` 返回 ipMasked、quotaScope、limit、remaining、resetAt、aiEnabled。服务器识别的网络前缀只作提示。
- `POST /api/v2/matches` 接受 disciplineIds、filters（query、schoolKeys、fieldCodes）、direction、summary、preferences（degree、entryYear、firstSchools、otherSchools）和 weights（CS 与跨学科请求使用 semantic、admission、activity、citations、school，数学单选见下文）。可带 8 至 80 位字母数字及下划线、连字符组成的 Idempotency-Key。相同主体及键重试成功响应时复用会话。处理中或异参返回 409。保留同源 Cookie。禁止自动重试。
- `POST /api/v2/matches/reorder` 只接受 matchId、完整 weights 和 page。候选固定，最多 100 人，每页 30 人。切换研究召回模式或数据版本返回 409，过期或不可读取的个人会话返回 410。会话有效 15 分钟，每主体最多 10 个。semantic 模式成功消费 1 次，keywords、structured、重排和空结果不收费。
- `POST /api/v2/drafts` 为统一套磁信入口：接收 `releaseId`、`appointmentId`、`experience`、`variant`（1 或 2）及可选布尔 `useAI`。默认免费生成核验模板；当 `useAI: true`（当前支持 CS 任职）时复用与旧版相同的 AI 配额扣减/退还链路并调用 `/internal/v2/drafts`。客户端先确认顺序和最大用量，逐封提交，失败或身份变化时停止。
- `GET /api/v2/advisors` 另支持 `ranking` 参数切换已发布的院校排名口径（`usnews_grad`、`csrankings`、`openalex`、`gras`、`qs_subject`）。

### 任职与版本补充

- 前端在本机按带学科前缀的 appointmentId 保存收藏。多选学科时按共同可比指标算分，多学科普通列表按姓名排序。仅确认同一 personId 时才在匹配结果中合并任职。
- CS 搜索参数和匹配 filters 可同时指定 degree 与 entryYear 作为明确开放的招生硬条件。preferences 中的学位和年份仅影响评分。学位支持 phd、ms、summer。未确认年份口径不算命中。
- CS 队列向旧起草接口附带 X-Release-ID，服务端核对目录摘要及任职，模板与内部 AI 起草使用同一份不可变资料，避免同日补导导致证据变化。另提供 POST /api/v2/drafts，接收 releaseId、appointmentId、experience 与 variant（1 或 2），只用当前目录生成免费核验模板。不同学科共用这一模板路径。

### 功能开关与硬条件

目录返回 matchingEnabled。设置 `V2_MATCHING_ENABLED=false` 并重建后端可停用匹配和重排，保留目录、收藏和起草。

CS 列表参数、匹配 filters 均接受成对的 degree 和 entryYear。勾选「只看明确招收」才将偏好复制到硬条件。没有对应入学年明确开放记录的导师会被过滤。仅设置 preferences 时保留缺少招生证据的导师。

### 候选范围与调权

研究权重大于零时，先在筛选范围内按研究相关性取最多 100 个候选，再计算综合分。院校偏好只改变候选内的顺序。需要限制院校时使用「院校」筛选。研究权重为零时改为结构化评分。跨这两种模式须重新匹配。当前学科不可比的指标、未填写目标的招生与院校项不计分，剩余可用权重总和必须大于零。

重排临时失败时保留原结果和句柄，允许手动重试。版本冲突或会话过期后重新匹配。可在装有 playwright-core 的环境运行 `CHROME_BIN=/path/to/chrome node --test frontend/preferences.test.cjs`，所有请求由本地测试样例响应。

新版页面提交匹配时附带目录提供的 releaseId。旧客户端可省略。目录内容已更新时在创建会话和预扣前返回 409。访客先请求 usage 取得 HttpOnly 会话 Cookie，后续请求复用 Cookie 和同一次操作的幂等键。硬筛选与软偏好同时指定招生目标时必须一致。超过 20,000 条合格任职时返回 400 和 scope_too_large，需先缩小范围。

| 返回字段 | 计数对象 |
|---|---|
| filteredTotal | 通过硬条件的任职 |
| evaluatedTotal | 首次匹配时进入综合评分的任职。结构化模式覆盖全部合格任职 |
| candidateCount | 保存供重排的任职，最多 100 条 |
| total | 当前权重下有分且完成人员去重的可翻页结果数 |

### 学科开放范围

后端环境变量 V2_DISCIPLINES 使用逗号分隔的学科代码，默认包含 cs、math、microelectronics、bio，显式设置可限制范围。变更后重建 backend 和 ai。仅展示有有效数据的学科，单科缺表、缺数据或校验失败时跳过。多科默认不勾选任何一项，表示按姓名浏览全部。每个开放代码都要在服务端注册评分策略，拼写错误或未注册会使启动失败。v2 目录与详情、任职 ID 直查、匹配、模板及带目录摘要 的起草使用相同的可见集合。被关闭的学科不会出现在这些结果中。旧会话包含已关闭的学科时重排返回 409。

这个开关控制 v2 的读取范围。库中原始记录、向量和旧版 CS 接口有各自的生命周期。完全撤下某个来源时须同时处理旧接口、归档、缓存和索引。当前在 `backend/internal/subjects/subjects.json` 统一注册 `cs`、`math`、`microelectronics`、`bio` 四个学科，并由 `scripts/test_subjects.py` 与 `scripts/doctor.py` 执行跨服务配置一致性校验。

### 数学试点

按学科项的 metrics 顺序解释 presets，按各自的 snapshotDate、firstYear、lastYear 展示统计期。单选 math 可按姓名或收录论文数排序。每条任职的 math 对象说明项目、任职类型、来源及论文覆盖范围。openalex_sample 表示样本，openalex_query_complete 只代表指定查询已取完。任职名录、项目申请截止日期和资助信息都不能证明导师正在招生。

```json
{
  "disciplineIds": ["math"],
  "direction": "geometric analysis",
  "preferences": {
    "math": {"track": "pure", "degree": "phd", "delivery": "campus"},
    "firstSchools": ["mit"]
  },
  "weights": {"semantic": 55, "program": 20, "activity": 15, "school": 10}
}
```

实际请求同时带当前 releaseId。track 支持 pure、applied，degree 支持 phd（含 PhD/ScD）、ms，delivery 支持 campus、online。每项可空。重排使用原会话对应的四项权重。数学单选不接收 CS 招生年份条件。CS 与数学混选时使用五键请求，只保留 semantic 和 school，清空学科专属偏好。

| 数学指标 | 默认权重 | 计算口径 |
| --- | ---: | --- |
| 研究契合 semantic | 55 | 研究方向、带分类体系的主题和论文标题参与召回。语义不可用时使用关键词并标记降级 |
| 项目契合 program | 20 | math.program.v1，已填条件中完全匹配的比例，三项均未填则停用 |
| 科研活跃 activity | 15 | math.activity.fractional.v1，七个完整年度内，每篇计 1 /（署名作者数 × 该作者机构数），乘以 0.9 的距末年年数次方，再求和 |
| 院校偏好 school | 10 | 首选 1，备选 0.7，其余 0，未选则停用 |

活跃度只用核心教职可核验的个人署名。按人员去重后，至少 30 位有观测值才计算数学学科内的 log1p 第 95 百分位，分项为 log1p(原值) 除以该分位值，上限 1。未归属、分布不足等缺项剔除，剩余权重重新归一化。缺项会降低覆盖率。各项目任职分别打分，同一 personId 保留候选中得分最高的项目。重排只处理原候选。默认权重和衰减系数是待真实数据评估的初值。

### 微电子试点

学科 ID 为 `microelectronics`。目录项的 `topicNames` 将方向代码映射为显示名，`fields` 仅包含当前数据中的方向。列表用重复的 `field` 参数筛选。单学科仅支持姓名及已发表论文数排序。`hasSchoolRank` 和 `hasComparableCitations` 均为 false。原 CS 学校名次不展示，也不参与匹配。

`POST /api/v2/matches` 示例使用零语义权重，可离线完成结构化匹配。实际页面另带当前目录的 `releaseId`。

```json
{
  "disciplineIds": ["microelectronics"],
  "filters": {"fieldCodes": ["analog", "eda"]},
  "preferences": {"topics": ["eda", "digital"]},
  "weights": {"semantic": 0, "admission": 0, "activity": 40, "citations": 0, "school": 0, "topic": 60}
}
```

- `fieldCodes` 限制候选，选中任一项即通过。`preferences.topics` 只用于微电子单学科匹配，选项不得重复。示例中仅有 EDA 标签的导师通过硬筛选，方向分为 0.5。修改方向时重新匹配，单独调权时沿用原候选及参照分布。
- 均衡预设依次为语义 40、招生 10、活跃度 15、引用 5、院校偏好 5、方向 25。引用的 5 为预留值，当前界面与后端均置零，各平台的观测值单独展示。没有目标的招生、院校、方向项也停用。剩余权重按有效项归一化。
- `microelectronics.activity.v1` 统计近五年内可归属的已发表成果。命中任一偏好方向的论文只计一次，无偏好时统计所有带领域标签的论文。以距采集年 d 年的成果权重 0.85 的 d 次方累加。没有可核验发表记录时为未知。学科内按同样的方向条件计算 log1p 后的 P95，少于 30 个观测或分母为零时剔除该项。
- 行对象 `microelectronics` 含 `topics`、`tier` 和 `sources`。短标签展示“待复核”，暂不施加未经评测的分数折扣。收藏用完整任职 ID，微电子从我的收藏调用 `/api/v2/drafts` 生成模板草稿，不消耗模型额度。混合学科只比较语义与院校偏好。

## 生物

- 学科代码为 `bio`（有效快照默认可见，向量同步另行授权）。`GET /api/v2/disciplines` 返回可用分面字典 `bioFacets`（`subfields`、`model_organisms`、`biological_systems`、`research_methods`、`disease_focus`），并声明 `hasSchoolRank: false`、`hasComparableCitations: false`、`hasPublicationActivity: false`。
- `GET /api/v2/advisors?discipline=bio` 支持 `field`（子领域）与 `organism`、`system`、`method`、`disease` 白名单硬筛选；禁用 `rank`、`citations`、`publications` 排序。行对象 `bio` 含 `department`、`roleGroup`、`labUrl`、`facets`、`sources` 与 `paperScope: "profile_selection"`；论文仅展示主页代表作，`advisor.publications` 与 `advisor.citations` 保持 `null`。
- `POST /api/v2/matches` 暴露四项指标 `semantic`、`admission`、`school`、`bioFacet`（`bio.facets.v1`，计算 `preferences.bio` 命中比例；`citations` 与 `activity` 暂不参与排名），支持 `filters.bio` 硬条件与 `preferences.bio` 软偏好分离。未填招生或生物偏好时自动停用并等比缩放剩余权重；跨学科混合仅比较 `semantic` 与 `school`。
