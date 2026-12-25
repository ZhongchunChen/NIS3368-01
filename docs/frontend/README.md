# 交留前端

正式服务、本机联调和离线演示共用 [页面逻辑](../../frontend/public/app.js) 和 [导师与收藏工作区](../../frontend/public/workspace.js)。

- **导师信息** 支持四学科（CS、数学、微电子、生物）灵活自定义筛选（类似 Excel 逐项添加共同字段条件）、排序、多榜单院校排名切换（可在账户设置切换 USN / CSRankings / OpenAlex / GRAS / QS 或关闭显示）、详情与收藏。正式服务支持在同一页启用 AI 权重调优与免费重排。旧链接 `#rank` 按论文数降序打开，`#match` 在匹配可用时开启 AI 搜索。
- **我的收藏** 保留「未分组」与自建收藏夹（已移除「全部」收藏夹），支持跨夹选择导师、填写个人经历、确认名单及逐封起草（仅提交上方预览文本，不再支持文件上传）。旧链接 `#draft` 跳转到收藏。
- **账户信息与协议页** 从右上角进入 `#profile`，查看账户资料、30 天换绑邮箱冷却状态、昵称编辑、今日 AI 配额、排名展示偏好与本机收藏统计；多标签页通过 `BroadcastChannel` 实时同步登录态。页脚提供服务条款、隐私政策、开放源代码协议（MITNC）、关于与独立意见反馈页（`#feedback`）。
- **启动失败与 404** 学科目录不可用或为空时显示友好错误与重试按钮；未知页面路径展示独立 `404.html`，API 路径保持 JSON 错误信封。

## 页面入口

正式环境由 Nginx 提供 [public/index.html](../../frontend/public/index.html)。本机联调运行 [server.cjs](../../frontend/server.cjs)，也可直接在浏览器打开 [demo.html](../../frontend/demo.html)，请保留同目录资源。本地预览使用示例数据或导入的 CS 快照，支持关键词筛选与模板起草。账号、AI 匹配和权重重排需要正式后端。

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

看到启动地址后保持终端运行，在浏览器打开 [本机联调页面](http://127.0.0.1:4173/)。退出时在服务终端按 `Ctrl+C`。可以在导师信息中收藏 Daniel Park，再到我的收藏勾选导师、填写经历并生成草稿。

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

接入后，本地页面可按导师名、研究方向和学校筛选，按姓名或论文数排序。未收录的指标用「—」展示。

转换产物属于本机数据，`faculty-catalog*.local.json` 已忽略。照片使用快照中的 HTTPS 链接，加载失败时显示姓名首字母。浏览器直接加载图片，使用无 Referer 的请求。

在 `frontend` 目录运行 `python -B -m unittest test_import_faculty.py` 可以复测导入规则。设置 `JIAOLIU_CATALOG` 后运行 `node smoke.cjs`，会校验快照接口的分页、详情、榜单和匹配。

## 接口与测试

正式页面已统一使用 `/api/v2` 访问目录、筛选、匹配、重排、起草（含 CS AI 起草 `useAI: true`）、账户与反馈接口；客户端在滚动升级期间仅通过安全只读探测 `/api/v2/health` 兼容旧版 `/api/v1`，绝不重放写请求。生产环境默认设置 `LEGACY_API_ENABLED=false` 关闭 `/api/v1`。预览数据适配器位于 [preview.js](../../frontend/preview.js)，不在正式站点静态资源目录内。

安装 playwright-core 并设置 CHROME_BIN 后，运行 `node --test frontend/preferences.test.cjs admin/maintenance.test.cjs` 可同时验证主站工作区与管理中心数据维护/运行看板。

接口请求和响应见 [接口约定](api.md)。安全设计、威胁和测试编号见 [安全开发与课程验收](security.md)。套磁信内容参考 [模板说明](outreach_templates.md)。

## 历史界面设计稿

设计稿保存在 [`design/`](design/)：

- [导师库初稿](design/01-faculty-directory-draft.png)
- [套磁信填写与低匹配提示](design/02-outreach-low-match.png)
- [信纸笔图标与校方个人主页](design/03-letter-icon-faculty-profile.png)
- [导师库筛选与详情](design/04-faculty-filters-detail.png)
- [智能匹配](design/05-smart-matching.png)
- [学术排名](design/06-academic-rankings.png)
- [套磁信草稿编辑](design/07-outreach-draft-editor.png)
