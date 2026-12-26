# 推荐排序的离线验收

先固定发布版本、合格任职和匿名问题，再比较召回策略。下列工具只读取本机 JSON。输入须使用合成或经授权且已脱敏的资料，禁止放入姓名、联系方式、IP、账号、会话句柄、完整简历或密钥。真实评测文件保存在仓库外的私有目录。

## 第一轮先检查召回截断

在源码目录（仓库内的 `src/`）运行 `(cd backend && go test -count=1 -v ./internal/handler -run '^TestRecallSensitivity$')`。每种偏好生成 32 个问题，每个问题有 500 个候选。每次先计算全量综合排序，再统计各方案前十名与全量前十名的重合比例。多路方案先取语义前 60 名，再从院校、活跃、招生、引用各补 10 个尚未入选的候选，同分时优先研究契合度。

| 合成权重 | 语义 50 | 语义 100 | 语义 200 | 多路 100 |
|---|---:|---:|---:|---:|
| 均衡 | 83.1% | 95.9% | 100% | 100% |
| 研究优先 | 99.4% | 100% | 100% | 100% |
| 活跃优先 | 79.1% | 98.1% | 100% | 99.7% |
| 院校 90%、研究 10% | 27.2% | 55.3% | 92.2% | 100% |

本轮揭示了院校偏好较强时的候选遗漏风险。模拟中已知所有候选的语义分，实际多路检索还需为补入的任职取回相似度。线上保留语义 Top 100。更换召回策略前需对同一批真实留出样本比较人工标签、耗时和用量。此表只反映模拟条件下的截断损失。

## 第二轮按同一证据池盲评

按 [合成样例](example.json) 组织输入。每个问题使用唯一代号和一个分层标签，例如院校、研究、招生或活跃。填写脱敏需求描述，列出候选的学科、独立核定的硬条件资格和可引用的证据原文。排名数组用统一的任职代号。已确认同一人的多任职先按同一口径去重。每个问题至少包含旧版 v1、新版 v2 和全量参考 full 三组顺序，full 要覆盖全部合格对象。可另列其他算法。提供理由时，quote 必须是对应候选 evidence 数组中的完整一项。

从源码目录（仓库内的 `src/`）执行以下命令。将示例替换为预先冻结的评测输入，将 PRIVATE 设为私有工作目录。

```sh
umask 077
SOURCE=backend/evaluation/example.json
python3 -m backend.evaluation.blind "$SOURCE" prepare "$PRIVATE/first.json"
python3 -m backend.evaluation.blind "$SOURCE" prepare "$PRIVATE/second.json" --round 2
```

只向评审人提供当轮表单。不同轮次的代号和顺序均会变化。只修改 grade，保留其他字段。先独立判断方向和偏好是否吻合，再检查解释是否得到引文支持。单人隔时重标可用于检查一致性，无法代替不同评审人的独立判断。

- 含 evidence 的问题用 0 至 3 分。0 表示无关，1 表示仅有主题交集，2 表示符合主要需求，3 表示有直接证据且高度吻合。
- 含 reason 和 quote 的问题用 0 或 1 分。只有全部关键论断都受给定证据支持才记 1。原文可核对的引文仍可能被误读。

```sh
python3 -m backend.evaluation.blind "$SOURCE" report "$PRIVATE/first.json" --repeat "$PRIVATE/second.json"
```

单轮可省略 --repeat 和第二个文件。重复标注必须使用同一个输入快照。报告仅列分层统计和两轮不一致数量。原始标签缺失、重复，版本混用，硬条件违规和越界引用均会使评测失败。

- hit@5 为前五位至少有一位评分达到 2 的问题占比，空结果算未命中。
- ndcg@10 的理想顺序取各算法前十名并集的人工评分降序，增益为 2 的评分次方减 1。全零问题跳过，分母见 ndcgCases。
- recall@10 比较算法前十名与全量参考前十名，分母为实际参考名单长度。空参考跳过，分母见 recallCases。
- reasonAccuracy 为人工确认有依据的理由数除以实际提供的理由数，必须同时看 reasons。没有理由时返回 null。
- disciplineCoverage 按学科统计有合格候选的问题中，前十名出现该学科的比例。

运行 `python3 -B -m unittest backend.evaluation.test_blind` 检查工具。示例中的合成分数仅用于检查计算。

## 2026-12-24 数学与计算机关键词回放

通过本地 `/api/v2/advisors` 分页读取数学 1,050 条、计算机 3,032 条任职。将公开的 `directions` 作为研究文本，排除“未收录研究方向”占位符，保留公开论文列表，跳过 `kind=other`。同一批记录分别运行旧版分词子串匹配和 `common.keywords.v2`，统计得分大于零的任职数。未按人去重，未应用学校偏好和候选上限。

| 学科 | 查询 | v1 | v2 |
| --- | --- | ---: | ---: |
| 数学 | 数论 | 0 | 70 |
| 数学 | 偏微分方程 | 0 | 60 |
| 数学 | 概率论 | 0 | 117 |
| 数学 | AI | 96 | 1 |
| 计算机 | 机器学习 | 310 | 819 |
| 计算机 | 强化学习 | 127 | 250 |
| 计算机 | NLP | 8 | 617 |
| 计算机 | ODE | 1,222 | 3 |

数学查询 AI 的新版命中来自完整短语 artificial intelligence，旧版的 96 条均未保留。公开方向可能是分类标签或截短摘要，线上检索使用更完整的研究文本。命中数只能描述覆盖范围，缺少人工相关性标注时无法据此推算准确率或前十名质量。

## 2026-12-25 四学科关键词回放（5,436 条真实任职）

在生物 16 校核验快照入库后，通过本地 `/api/v2/advisors` 分页读取四学科全量公开任职（计算机 3,032、数学 1,050、微电子 514、生物 840，共 5,436 条），按相同口径对比旧版分词子串匹配（`v1`）与四学科双语概念词表（`common.keywords.v2`）：

| 学科 | 任职总数 | 查询 | v1 | v2 |
| --- | ---: | --- | ---: | ---: |
| 微电子 | 514 | 集成电路 | 288 | 307 |
| 微电子 | 514 | 模拟电路 | 0 | 24 |
| 微电子 | 514 | 半导体器件 | 175 | 228 |
| 微电子 | 514 | EDA | 59 | 51 |
| 微电子 | 514 | 硅光 | 47 | 57 |
| 微电子 | 514 | 存算一体 | 80 | 83 |
| 生物 | 840 | 细胞生物学 | 17 | 103 |
| 生物 | 840 | 神经科学 | 11 | 94 |
| 生物 | 840 | 基因编辑 | 0 | 29 |
| 生物 | 840 | 结构生物学 | 8 | 49 |
| 生物 | 840 | 免疫学 | 2 | 50 |
| 生物 | 840 | 肿瘤 | 7 | 118 |

数学（1,050 条）与计算机（3,032 条）的回放结果与 2026-12-24 保持一致。微电子短词 `EDA` 由 59 降至 51，去除了子串误命中；生物与微电子中文概念查询召回率显著提升。预设权重标定（`calibrate.py fit`）与准入门禁（`calibrate.py gate`）仍需基于真实脱敏人工盲标样本执行，禁止使用合成标签替代。

## 第三轮：科学化指标、自适应权重标定与准入门禁

`common.keywords.v2` 已扩展至四学科（CS、数学、微电子、生物）双语概念词表，兼顾英文词边界与中文术语映射。在保持原有双盲协议兼容的基础上，评估套件进一步补齐统计学检验与离线自适应演化闭环（严格离线、零 PII、零网络/数据库访问）：

1. **扩展 IR 指标、标注信度与显著性检验（`backend.evaluation.blind`）**：
   - 除 `hit@5`、`ndcg@10`、`recall@10`、`reasonAccuracy`、`disciplineCoverage` 外，同步输出 `ndcg@5`、`mrr@10`、`err@10`、`precision@5` 与全量 `overall` 汇总。
   - 重复盲标（`--repeat`）自动计算一致率 `agreementRate`、非加权 Cohen's $\kappa$（`cohenKappa`）、二次加权 $\kappa$（`weightedKappa`）及理由一致度 `reasonKappa`。
   - `significance` 板块对各方案相对 `v1` 执行确定性配对自助法（1,000 次重采样）95% 置信区间与双侧精确符号检验 `pValue`。
2. **隐私守卫、K 折交叉验证权重标定与准入门禁（`backend.evaluation.calibrate`）**：
   - `check-privacy`：拒绝包含邮箱、手机号、IPv4、JWT 或 `sk-` 密钥的输入文件。
   - `fit`：1:1 复现 Go `Engine.Score` 缺项重归一化、语义优先次级排序与 `personId` 去重规则，在 100 分单纯形网格上执行 K 折交叉验证，输出折外（Out-of-Fold）最优权重与配对自助法结论，防止小样本过拟合。
   - `gate`：基于 5 项硬门禁（标注信度 $\kappa$、全局 `ndcg@10` 提升及 95% CI 下界、`hit@5` 非回退、分层不退化、推荐理由忠实度）给出 `promote` / `hold` / `reject` 裁决及可归档 Markdown 报告。

```sh
# 隐私自检
python3 -m backend.evaluation.calibrate check-privacy "$SOURCE"

# 双盲准入门禁（支持 --markdown 输出审计摘要）
python3 -m backend.evaluation.calibrate gate "$SOURCE" "$PRIVATE/first.json" --repeat "$PRIVATE/second.json" --markdown

# 离线 K 折自适应权重标定
python3 -m backend.evaluation.calibrate fit "$PRIVATE/calibration_dataset.json" --step 10 --folds 5 --markdown

# 回归测试
python3 -B -m unittest backend.evaluation.test_blind backend.evaluation.test_calibrate
```

## 2026-12-26　计算机学科小样本预评

本次使用旧版开发库的 2026-12-25 计算机目录和 12 个预设需求。先给任职分配代号，只保留常见的官方研究标签及院校编号。只要有一个查询概念命中就入选。v1 取方向前 100 项，v2 先取方向前 80 项，再从其余候选中按方向分补至多 20 个首选院校任职，空位继续按方向补齐。full 使用全部命中项。三组均调用 Go 的 rank 按题设权重排序，同分按方向分和固定代号排序。这里模拟候选截断，线上关键词回退仍先全量排序。该实验未调用向量服务。

目录中有 3,023 条任职，966 条有入选标签。12 题各有 128 至 360 个符合条件的任职。前十并集共 133 个评分项，只有 4 题的前十顺序有差异。即使这 4 题全部改善，双侧符号检验的最小 p 值也只有 0.125，达不到 0.05。此次仅用于试评和诊断，不能据此调整权重或上线。正式评估应预先冻结更多独立问题、真实召回记录和解释证据。

### 复现与收表

下列命令在源码目录（仓库内的 `src/`）运行。仅在已获准读取的本地开发快照上执行 SQL。查询仅读取方向标签和院校分组，不接收真实用户资料。生成后人工检查去重标签，确认不包含个人资料或联系方式。用新建的私有工作目录，保留原始冻结文件，避免混用轮次。

```bash
umask 077
PRIVATE=$(mktemp -d "$HOME/jl-review.XXXXXXXX")
docker exec -i jiaoliu-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -BN --default-character-set=utf8mb4 jiaoliu' < backend/evaluation/topics.sql > "$PRIVATE/topics.tsv"
cut -f2 "$PRIVATE/topics.tsv" | sed 's/ | /\n/g' | sort -u
(cd backend && JL_PILOT_DIR="$PRIVATE" go test -count=1 -v ./internal/handler -run '^TestTopicPilot$')
python3 -B -m backend.evaluation.forms "$PRIVATE"
```

组织者保留 topics.tsv 和 source.json，只向每位评审人提供对应的 review-1.html 或 review-2.html。表单可离线打开，按 0 至 3 打分，左右键翻页。浏览器允许时进度保存在本机，全部评分后可导出 JSON。两位评审人独立完成，再将 grades-1.json、grades-2.json 放入原私有目录。首轮用于质量指标，第二轮用于一致性复核。评审人只看表单，不查看统计或算法排名。

```bash
python3 -B -m backend.evaluation.blind "$PRIVATE/source.json" report "$PRIVATE/grades-1.json" --repeat "$PRIVATE/grades-2.json" > "$PRIVATE/report.json"
python3 -B -m backend.evaluation.calibrate gate "$PRIVATE/source.json" "$PRIVATE/grades-1.json" --repeat "$PRIVATE/grades-2.json" --markdown > "$PRIVATE/gate.md"
```

门禁返回 3 表示证据不足暂缓，1 可能表示拒绝或输入错误，需检查错误输出和报告。此次没有生成推荐理由，reasonAccuracy 为空。评审表不得预填或使用评分器输出充当人工标签。
