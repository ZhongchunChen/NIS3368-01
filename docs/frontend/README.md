# 交留前后端联调版

这一版将导师库、学术排名、智能匹配、套磁信接到同一个本地服务。前端保留四张 UI 初稿的布局。联调服务使用 Node.js 标准库，导师数据、匹配规则与邮件模板可由组内正式服务替换。

## 页面入口

- **前后端联调**。从 [`frontend/server.cjs`](../../frontend/server.cjs) 启动，浏览器通过本机 HTTP 访问。服务首页加载 [`frontend/public/index.html`](../../frontend/public/index.html)、样式和 API 客户端，用来联调导师库、榜单、匹配和套磁信。
- **离线 UI 演示**。[frontend/demo.html](../../frontend/demo.html) 可以直接在浏览器打开。它内置示例数据和交互逻辑，适合离线评审界面。

## 启动与验证

需要 Node.js 20 或更新版本。项目使用 Node.js 标准库。打开 CMD 或 PowerShell，在仓库根目录 `NIS3368-01` 运行：

```text
node --version
node .\frontend\server.cjs
```

如果终端已经在 `frontend` 目录，运行：

```powershell
node server.cjs
```

看到启动地址后保持终端运行，在浏览器打开 [本机联调页面](http://127.0.0.1:4173/)。退出时在服务终端按 `Ctrl+C`。可以先在导师库用学院和专业筛选，随后到智能匹配点击「开始匹配」。从 Daniel Park 的匹配结果打开套磁信，侧栏会提示研究方向重合较少，仍可点击「生成草稿」，然后编辑或复制。

在 `frontend` 目录运行自动测试：

```powershell
node test.cjs
```

自动检查覆盖 API 处理器、前端请求适配器和页面交互模拟。运行 `node smoke.cjs` 可启动临时本机 HTTP 服务，实际请求页面和草稿接口。启动服务后，也可以在另一终端查看健康检查。

```powershell
Invoke-RestMethod http://127.0.0.1:4173/api/v1/health
```

默认仅监听本机回环地址。端口冲突时，可以在启动服务的终端先设置 `$env:PORT = '4174'`，并使用对应的新端口访问。

## 接入小组导师快照

小组仓库提供 `data_update/` 的资料导出和 `database/` 的 MySQL 导入。交留本地服务可读取同一份发布快照，再通过 API 给页面提供数据。下面在 `frontend` 目录执行，转换需要 Python 3.9 或更新版本。

```powershell
python .\import_faculty.py "C:\资料\美国CS研究生Top30" --output .\faculty-catalog.local.json
$env:JIAOLIU_CATALOG = (Resolve-Path '.\faculty-catalog.local.json').Path
node server.cjs
```

输入目录应包含 `覆盖与来源.json` 和 `分校压缩包/`。可以用已解压的总 ZIP 中的资料目录，或自动更新目录下 `faculty_data/history/latest/美国CS研究生Top30/`。转换按上游 `faculty.jsonl` 与 `publications_YYYY_YYYY.jsonl` 核对学校、导师 ID、论文关联和人数。新一轮转换时可以给 `--output` 传一个新文件名。

接入后，导师库、详情、榜单与关键词匹配使用快照。榜单按所选年份的 DBLP 论文数排列，Scholar 引用保留全时段口径，缺失指标用「—」展示。学院字段缺失的条目保留空值。该快照为美国 CS 师资，专业过滤统一使用「计算机科学」。套磁仍用本地模板，匹配仍用关键词。真实模型、账号与 MySQL 的 REST 服务由组内后继实现提供。

转换产物属于本机数据，`faculty-catalog*.local.json` 已忽略。照片使用快照中的 HTTPS 链接，加载失败时显示姓名首字母。浏览器直接加载图片，使用无 Referer 的请求。

在 `frontend` 目录运行 `python -B -m unittest test_import_faculty.py` 可以复测导入规则。设置 `JIAOLIU_CATALOG` 后运行 `node smoke.cjs`，会校验快照接口的分页、详情、榜单和匹配。

## 组内合并

| 位置 | 当前职责 | 合并时怎么接 |
|---|---|---|
| `public/index.html` | 页面壳和 API 前缀 `data-api-base` | 正式服务和页面同源时，在此修改接口前缀。 |
| `public/api-client.js` | 列表、详情、筛选字典、排名、匹配、草稿的请求适配 | 组内路径、字段或分页结构有差异时，在这里做请求和响应映射。核心页面继续消费文档约定的结构。 |
| `public/app.js`、`public/app.css` | 四张初稿对应的界面、渲染和交互 | 复用页面组件。收藏和编辑中的草稿由浏览器持有，接入账号系统后再决定保存方案。 |
| `server.cjs`、`catalog.cjs` | 联调 API、虚构导师和示例算法 | `advisorList` 接数据层，`academicRankings` 接榜单服务，`matchProfile` 接向量检索，`createDraft` 接模型或正式模板服务。 |

两端可以用同一个 HTTP 来源联调。前后端采用不同开发端口时，可由前端开发服务将 `/api/v1` 代理到组内后端。生产身份、会话、安全响应头和访问控制按正式部署设计配置。

接口请求和响应见 [接口约定](api.md)。安全设计、威胁和测试编号见 [安全开发与课程验收](security.md)。套磁信内容参考 [模板说明](outreach_templates.md)。

## 界面设计稿

设计稿保存在 [`design/`](design/)：

- [导师库初稿](design/01-faculty-directory-draft.png)
- [套磁信填写与低匹配提示](design/02-outreach-low-match.png)
- [信纸笔图标与校方个人主页](design/03-letter-icon-faculty-profile.png)
- [导师库筛选与详情](design/04-faculty-filters-detail.png)
- [智能匹配](design/05-smart-matching.png)
- [学术排名](design/06-academic-rankings.png)
- [套磁信草稿编辑](design/07-outreach-draft-editor.png)
