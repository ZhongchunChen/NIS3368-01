# 交留小组作业交付物

按《小组作业考核内容及文档模板》表 1-2、表 1-3 和附录 B.1–B.3 整理。实现依据为本仓库提交 `8256936`。v0.2 增补多学科接入、用户可调匹配和扩容设计，文中用「规划」区分拟议功能与现有实现。

| 阶段 | 交付物 | 内容 |
| --- | --- | --- |
| 需求分析 | 需求规格说明书 · [Word](需求规格说明书.docx) · [Markdown](需求规格说明书.md) | 功能用例、活动流、滥用分析、安全需求及验证追踪 |
| 需求分析 | 项目章程 · [Word](项目章程.docx) · [Markdown](项目章程.md) | 一页，含目标、范围、分工与里程碑 |
| 系统设计 | 系统设计说明书 · [Word](系统设计说明书.docx) · [Markdown](系统设计说明书.md) | 总体架构、数据字典、代码映射、模块接口、关键时序和安全设计 |
| 系统设计 | 威胁建模报告 · [Word](威胁建模报告.docx) · [Markdown](威胁建模报告.md) | DFD、信任边界及覆盖 STRIDE 六类的 12 条基线威胁及 5 条规划威胁 |

## 中期演示

[打开 20 页 HTML 汇报](pre.html)。演示内嵌本地截图和选用的 PlantUML 插图，可离线播放。使用左右方向键翻页，按 `F` 全屏。点「编辑」后可拖拽文字、双击改字、调整字号。点击图片后可拖动位置、拖拽右下角缩放，或在工具栏输入宽高、调整显示方式以及上传替换图片。浏览器保存本机修改，下载的独立 HTML 也会包含文字和图片的改动。

## 图源和正文对应

Word 文档已嵌入插图。下表列出同版的 PlantUML 源码和 PNG 预览。

| 正文图号 | 名称 | 图源 | 预览 |
| --- | --- | --- | --- |
| R-01 | 功能用例图 | [PlantUML](diagrams/R01-use-cases.puml) | [PNG](figures/R01-use-cases.png) |
| R-02 | 滥用用例图 | [PlantUML](diagrams/R02-misuse-cases.puml) | [PNG](figures/R02-misuse-cases.png) |
| R-03 | 生成活动图 | [PlantUML](diagrams/R03-generation-activity.puml) | [PNG](figures/R03-generation-activity.png) |
| R-04 | 用户可调匹配活动图（规划） | [PlantUML](diagrams/R04-preference-activity.puml) | [PNG](figures/R04-preference-activity.png) |
| D-01 | 组件图 | [PlantUML](diagrams/D01-components.puml) | [PNG](figures/D01-components.png) |
| D-02 | 账号及关系快照类图 | [PlantUML](diagrams/D02-classes.puml) | [PNG](figures/D02-classes.png) |
| D-03 | 登录与后续授权时序图 | [PlantUML](diagrams/D03-auth-sequence.puml) | [PNG](figures/D03-auth-sequence.png) |
| D-04 | 生成隔离与降级时序图 | [PlantUML](diagrams/D04-generation-sequence.puml) | [PNG](figures/D04-generation-sequence.png) |
| D-05 | 部署草图 | [PlantUML](diagrams/D05-deployment.puml) | [PNG](figures/D05-deployment.png) |
| D-06 | 跨学科与水平扩容组件图（规划） | [PlantUML](diagrams/D06-expansion-architecture.puml) | [PNG](figures/D06-expansion-architecture.png) |
| D-07 | 跨学科关系模型（规划） | [PlantUML](diagrams/D07-discipline-data.puml) | [PNG](figures/D07-discipline-data.png) |
| D-08 | 多路召回与用户加权时序图（规划） | [PlantUML](diagrams/D08-weighted-ranking.puml) | [PNG](figures/D08-weighted-ranking.png) |
| T-01 | 数据流图 | [PlantUML](diagrams/T01-dfd.puml) | [PNG](figures/T01-dfd.png) |
| T-02 | 偏好及数据发布增量 DFD（规划） | [PlantUML](diagrams/T02-expansion-dfd.puml) | [PNG](figures/T02-expansion-dfd.png) |

在仓库根目录使用 PlantUML 与可用的中文字体生成插图。

```sh
plantuml -charset UTF-8 -tpng -o ../figures docs/homework/diagrams/*.puml
```

从 `M-02 → T-03 → SR-03 → V-03` 可追踪账号越权场景、设计与测试入口。组员姓名和课内日期由小组填入项目章程。验证编号指向现有测试入口或待验收项。
