# Faculty data updates

The crawler verifies appointments from the official directories of 30 U.S. computer science programs. It corroborates affiliations with CSRankings, checks public recruitment notices and named profiles, and indexes confirmed DBLP authors. Source failures and coverage gaps are recorded in each release. A failed lookup during an incremental run can retain the last verified observation.

## Collect a microelectronics cohort

Run this command from the repository root using Python 3.10 or newer.

```sh
./data_update/refresh-faculty microelectronics --output ./microelectronics-run
```

Choose a new output directory for each run. The crawler creates a fresh working directory and writes the offline search page, CSV lists, JSONL dossiers, publication ledger, coverage and source reports to `微电子导师库/`. This command leaves the CS scheduler, CS releases and MySQL database untouched. To use a code-only bundle, run `python3 faculty-refresh.pyz microelectronics --output ./microelectronics-run`.

The default cohort starts from 30 US schools and uses EE/ECE departments, materials science and applied physics programs, graduate directories, and research centers. Coverage varies by school. Inspect source warnings and the number of appointments after every run. University pages may block a direct request. An independent reading of an official source is never shipped as a default seed. It carries no ECE ranking. To change the school subset or website selectors, pass `--sources path/to/specs.json` using the structure in `microelectronics_sources.json`. School keys must have metadata in `school_sources.json`. Confirm source warnings and per-school coverage after changing selectors. The code in `cs30/microelectronics.py` defines the ten overlapping subject labels.

The full run uses DBLP, OpenAlex, Crossref, ORCID, Semantic Scholar and faculty or lab websites for the five-calendar-year publication window. Set `OPENALEX_API_KEY_FILE` to a private credential file for authenticated access. Author totals are displayed separately for OpenAlex, Google Scholar and Semantic Scholar. Split records remain unresolved without independent papers or explicit identifiers. Group sites are followed to research, people, PI, publication and joining pages. A shared lab paper list alone does not assign a publication to an individual. Missing counts remain blank. Use `--profiles-only` to skip bibliography and citation lookups. A directory listing, post or lab link alone cannot establish a current PhD opening.

The listing separates matching page and paper evidence, direct page evidence, repeated title evidence and short labels. The repeated-title test requires at least two different normalized titles under the same topic with one published item. Short labels alone are flagged and excluded in `排除短标签.csv`. Broader indications and isolated paper matches go to the review file. Per-school ZIPs follow the CS archive layout. The CS importer rejects microelectronics manifests because the tables share date-based keys. Validate the extracted export with the [microelectronics importer](../database/README.md#微电子) before applying a complete batch. Source rank fields refer to the CS sampling frame. The optional `--compare-cs /path/to/美国CS研究生Top30` compares same-school names, profile URLs and identifiers only after classification. Unmatched records can include name variants and transfers.

## Docker 四学科统一更新

在源码目录（仓库内的 `src/`）操作。一个 `data-update` 容器顺序处理 CS、数学、微电子和生物，减少对共用论文来源的并发请求。每个学科独立校验、提交事务和记录状态。一个学科失败时继续执行其他学科，手动批量命令最终返回非零退出码。已成功入库的学科保留结果。

### 初始化

新建 MySQL 数据卷时 Compose 自动加载四套表。**已有数据卷**不会重新执行初始化脚本，先备份，再由管理员补建缺少的表。以下命令适用仓库自带的 MySQL 服务，重复执行可跳过已存在的表，不会修改旧表的列定义。

```bash
docker compose up -d --wait mysql
for subject in math micro bio; do
  docker compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot "$MYSQL_DATABASE"' \
    < "database/${subject}_schema.sql" || break
done
docker compose build data-update
```

使用独立导入账号时，先按[数据库说明](../database/README.md)授予各自的导入角色。CS 读取 `IMPORT_MYSQL_USER` 和 `IMPORT_MYSQL_PASSWORD`。数学、微电子和生物分别使用 `MATH_MYSQL_*`、`MICRO_MYSQL_*`、`BIO_MYSQL_*` 的 USER 和 PASSWORD。未指定学科账号时沿用统一导入账号，须确保该账号已有对应表权限。运行时不需要 root 或建表权限。

运行代理可在 .env 设置 `FACULTY_PROXY=http://host.docker.internal:7890`。若 rootless Docker 无法通过 host-gateway 访问宿主代理，使用容器可达的宿主网卡地址。构建阶段的 `BUILD_HOST_PROXY` 由本地构建覆盖配置提供，与运行代理分开。可在启动前用下列命令检查连通性。

```bash
docker compose run --rm --no-deps --entrypoint python data-update -c \
  'import requests; print(requests.get("https://biology.mit.edu/robots.txt", timeout=15).status_code)'
```

### 手动执行

以下三步分别用于采集并校验、从磁盘复核、重新校验并导入最近的手动批次。前两步无需启动数据库。只想先收集样本做分析时，执行第一步即可。

```bash
docker compose run --rm --no-deps data-update collect --all
docker compose run --rm --no-deps data-update verify --all
docker compose run --rm data-update sync --all
```

也可直接执行 `docker compose run --rm data-update run --all` 完成一次四学科采集、校验和入库。每次 run 都开始新一轮，入库失败后请用 sync 重试。将 --all 换为 cs、math、microelectronics 或 bio 可只操作一个学科。为兼容早期命令，不指定学科的 run 和 sync 仍分别执行 CS 增量更新和 CS 历史发布包补导。

生物学手动任务在生成目录报告后遇到连接超时，可以先恢复网络。若需代理，请将 `FACULTY_PROXY` 设为容器可达的代理地址。使用同一数据卷执行 `docker compose run --rm data-update resume bio`，保留 MIT、斯坦福批次和已成功的学校目录，只重抓失败目录，再继续采集主页。该命令仅采集和校验。状态为 `verified` 后，执行 `docker compose run --rm data-update sync bio` 入库。

生物学的 `run bio` 和 `sync bio` 按学校校验。若目录抓取失败、主页采集暂停或覆盖率不足，系统从当前已发布快照保留该校的任职和论文，沿用原观测日期。其余学校正常更新，合并后在同一事务中入库。`verified.json` 的 `retainedSchools` 列出沿用旧数据的学校。若缺少对应历史记录、文件计数不一致或没有合格的新数据，停止发布。

离线校验不访问数据库。如果主页采集已生成全量报告，但因部分学校未通过而标记为 `invalid`，可运行 `docker compose run --rm data-update sync bio` 重新校验并合并历史记录，无需重新采集。

- **CS** 手动指定学科或 --all 时使用独立的全新采集目录。核对 30 校、档案、论文与归属，质量报告存在严重告警时停止导入。定时任务保留原来的增量历史和失败恢复。
- **数学** 采集当前五校，每院系最多额外请求 10000 个主页，每校每年最多 100 页论文。检查快照摘要、项目名录、五校任职和论文引用关系，无匹配论文时停止导入。查看 completeQueries 判断论文查询是否完整，样本统计仍按样本口径使用。
- **微电子** 包含论文与引用查询。核对配置内的学校、名录卡片、标签、导师和论文归属计数。无匹配方向的导师与目录采集失败分开处理。
- **生物** 自动串联 MIT、Stanford 以及其余 16 校的目录、抽样和全量流程。前两校须为完整成功批次。其余学校同时检查目录人数、实际匹配人数、暂停标记及全量覆盖率，要求身份匹配至少 90%、职称至少 70%、研究信息至少 60%。缺校、抽样或部分失败的包不会进入自动导入。

### 定时运行与恢复

```bash
docker compose up -d --build data-update
docker compose logs -f data-update
docker compose run --rm --no-deps data-update status
docker compose stop data-update
```

启动后默认在北京时间 23:59 调度。新安装从下一个时间点开始，已有调度记录时补跑最近到期的任务。CS 每日一次，其他学科默认每 7 天一次。在 .env 修改 `FACULTY_SCHEDULE_TIME` 和 `FACULTY_INTERVAL_DAYS` 后重新执行 up，设为 1 可每日更新四科。数学任务已合并到 data-update。升级时先停用旧的 math-data-update 容器，避免重复调度。

通过校验的定时批次遇到 MySQL 故障后保留在磁盘，调度器在本轮结束后等待五分钟再尝试入库。CS 沿用原来的五分钟失败重试。其他学科的采集或校验失败保留现场，下一个每日时间点再采集。遇到来源限流时应按来源要求暂停。手动批次与定时批次分开，手动 collect 不会被定时任务自动发布。

默认卷 faculty_data 挂载到 /workspace/faculty_data。jobs/<学科>/ 下的 manual.json 和 schedule.json 分别记录批次目录和状态，批次内的 verified.json 是校验摘要。CS 增量状态仍使用 history/database-update.json。每次独立采集保留批次和缓存，需监控可用空间并在备份后清理不再使用的历史文件。宿主目录挂载时设置 FACULTY_DATA_DIR、FACULTY_DATA_UID 和 FACULTY_DATA_GID，保证运行用户可以写入。

采集配置不会改变应用的 V2_DISCIPLINES 或向量同步开关。已开放学科写入后可能被现有 AI 同步服务读取，离线测试请使用独立数据库或仅执行 collect。

## Run the crawler on the host

Use Python 3.10 or newer. The launcher creates a virtual environment and installs the crawler dependencies.

```sh
./data_update/refresh-faculty run
./data_update/refresh-faculty verify
./data_update/refresh-faculty init --from-bundle /path/to/faculty-refresh.pyz
```

The default host output is `faculty_data/history/latest/`, a symlink to a verified version. The contents retain the existing snapshot directory and archive filenames so the frontend importer, MySQL importer and offline search page can read previous and new releases. `变更.json` records additions, revisions, source failures and outstanding evidence. `发布校验.json` records verification results. The worker stores its MySQL journal alongside the release pointer.

Use the optional macOS launchd schedule for a crawler-only setup.

```sh
./data_update/refresh-faculty schedule preview
./data_update/refresh-faculty schedule install
./data_update/refresh-faculty schedule status
./data_update/refresh-faculty schedule remove
```

To rebuild a portable `faculty-refresh.pyz`, run `python3 data_update/build_bundle.py` with a verified baseline and its appointment audit available under `data_update/baseline/`. The `init --from-bundle` command also imports earlier Chinese-named bundles.

## Biology profiles

Run from `data_update/` with the same dependencies. Set `JIAOLIU_BIO_OUTPUT` to choose a batch directory outside the repository.

```sh
python3 -m biology --all-profiles                 # MIT and Stanford
python3 -m biology.directory_index               # print the directory path for 16 more schools
python3 -m biology.profiles --directory "<path>" --full
```

The last command samples up to 20 profiles per school. Full collection requires 90% name matches, 70% title coverage and 60% research coverage. Use `--batch <path>` to resume or add `--offline` to reprocess cached pages. Results include JSONL profiles, publication links and coverage reports. No database writes or automatic publication.

## Test

From the repository root with the crawler dependencies installed:

```sh
PYTHONPATH=data_update python3 -B -m unittest discover -s data_update/tests -v
```

## Checking missing fields

Each verified release now has a sibling file `字段缺口.jsonl` next to `本轮更新.md`. It names the missing fields, school and personal URLs, URL attempts, identity checks, and Scholar status for each unresolved record. A single record can have multiple gaps. The report distinguishes a directly listed research area or quotation from topic inference. The original ZIP layout and required JSON keys are unchanged.

The crawler checks directory cards, institutional profiles, and up to two personal website candidates per confirmed source. It checks the name again before using a linked page. It supports responsive and lazy images, matching Person metadata, inline research labels, accordion panels, and short research statements. Valid Drupal files under `/sites/default/files/` are retained. The MIT EECS directory supplements unambiguous catalog matches only. Photo coverage counts URLs, not downloaded or face-verified images.

A profile link alone does not supply a citation count. Scholar's all-time cell takes precedence. A precisely labelled, author-linked total on the faculty page can be used if the profile is inaccessible. This has `measurement_source=linked_profile_widget` with the URL, quotation, author ID and observation date in `measurement_evidence`. Lower bounds are separately reported under `refresh.citation_reports`. Conflicting IDs are marked for review. A successful direct reading is reused for 14 days with its original date. Missing readings are attempted first. A rate limit or verification challenge still pauses that source.

## Publication diagnostics

Every run produces `逐校采集诊断.json` next to the change report. For each school it separates records, portrait URLs, direct research evidence, missing identity-confirmed pages, Scholar links, citation readings including history, DBLP profiles and unresolved name variants. `source_attempts` counts URL attempts. Check `scholar_checks` for identity mismatches or retained observations before using citation coverage.

A cold start can now recover author records from the DBLP XML dump. A matching primary name requires a corroborating named URL, a Scholar ID or a unique unnumbered name and an exact institution match on a confirmed school appointment. Multiple candidates, conflicting direct PIDs and unresolved prior reviews stay out of automatic linking. See `refresh.dblp_identity` for the evidence. The author lookup cache is indexed by dump revision. Its initial build requires a sequential scan of the local dump. DBLP publication counts and Google Scholar citation totals remain separate.

New same-school name variants are merged only in unambiguous pairs supported by the same institutional contact or a matching Scholar identifier. Existing IDs are preserved. UCSD CSE primary faculty missing a title can be checked against the institutional register. A derived profile URL is a lookup hint, and the register must independently supply the name, school, CS department and professor title.

## A clean network run

On macOS or Linux, run `./data_update/refresh-faculty run --fresh` from the repository root. This creates a unique directory under `faculty_data/history/isolated/` for inputs, history, HTTP responses, rendered pages, photos, citation requests and DBLP. It skips historical dossiers and embedded seeds. The output identifies the exact release path. A second run with `--fresh` starts over in another directory. For regular incremental updates use `run` without this flag. Verify a specific version using `verify --version PATH`.

Build an executable archive without any historical records using `python3 data_update/build_bundle.py --code-only`. Use `python3 faculty-refresh.pyz run --fresh` to collect into a new namespace. The package contains neither a browser nor API secrets. Install the crawler requirements and Chromium with `python -m playwright install chromium --only-shell` under the same Python environment, or point `CS30_CHROMIUM` to an installed Chromium executable. On macOS a local Chrome installation is also supported. Without an available browser the run keeps the HTTP result and records browser_unavailable.

## Public author citations

Use `OPENALEX_API_KEY` and optionally `S2_API_KEY` as environment variables. A local run also accepts `OPENALEX_API_KEY_FILE` or `S2_API_KEY_FILE` pointing to a private, untracked file. For Compose, configure the two key values in the untracked .env file. No keys are bundled. The API client uses authentication headers, stops on exhausted allowance and keeps ambiguous matches unresolved. Only use a free-budget key for a free-budget run. OpenAlex usage is estimated per run with a conservative limit and a low-balance stop. Account-level caps are managed by the provider.

Google Scholar remains in `google_scholar`. The independent `citation_metrics.openalex` and `citation_metrics.semantic_scholar` objects contain status, author ID, evidence, count, source URL and observation date when verified. The normalized faculty table stores both in the JSON profile. `citationSources` in the public advisor projection exposes only the source, date, count, status and URL. A missing number stays null. The total coverage is the number of profiles with at least one author-level total; totals from different providers must not be added or compared in a single ranking. Existing ranking and preference calculations still use the Google Scholar column.

The crawler checks ORCID and name, direct author links, or matching names with unambiguous recent institutional affiliations. A second route requires two different publication identifiers with matching authorship. A single paper, a cited-by string in a biography or a maximum over several author profiles cannot select an author. XML author identifiers are corroborated before reuse. The report lists cross-index differences greater than tenfold with a maximum of at least 500 and shared IDs separately. Such flags are screening criteria only.

## Monitoring and publication

- `质量监控.md` and `质量监控.json` give overall and per-school counts, source status, and issues. Check `引用待核.json`, `逐校采集诊断.json`, `字段缺口.jsonl` and the source-problem list in `变更.json` for detailed causes.
- JavaScript fallback applies to successful pages with signs of unrendered content. It uses disposable browser contexts and never retries failed identity verification by bypassing access controls. Photo probes request small initial chunks for signature checking and discard the bytes.
- With at least ten matched records, a 20 percentage-point drop in a monitored field raises a critical alert. A loss of over 30% of a prior roster of at least ten, no readable university source or an empty school also trigger critical alerts. Affected prior releases stay current. In a scheduled MySQL workflow a critical candidate is kept for review before publication. A clean first run has no previous coverage baseline. Its absolute low-coverage warnings are separate from longitudinal regressions. A manual, isolated run can retain a diagnostic release even for a partial first snapshot.
- `render_javascript`, `render_limit`, `additional_citations`, `check_photos` and `protect_publication` are in settings.json. A limited source or a missing optional browser does not erase successful results from other sources.

For an offline review open `30校字段覆盖.html` in the release directory. It can switch between counts, percentages and missing values and sort schools by field. `逐校字段覆盖.csv` contains the same numerators and denominators. The issuer for a Google Scholar value is always distinct from OpenAlex or Semantic Scholar, even when the page shows another source as a fallback.

An ORCID hit by itself cannot publish an OpenAlex reading. It also needs a recent school affiliation (the current year or one of the preceding six years) or a second check against at least two publications. An author-ID conflict in that check sets the usable total to null and keeps the rejected evidence in the review log. No key is embedded in release files, and the source-specific status is preserved when a remote API pauses.

## Multi-source paper and application evidence

Run `python3 faculty-refresh.pyz run --fresh` with a newly built code-only bundle or `./data_update/refresh-faculty run --fresh` from the repository. The isolated directory contains a new database and no prior faculty archive. The runtime can reuse a response only within that run. An OpenAlex API key can be supplied via `OPENALEX_API_KEY_FILE`. The bundle never includes credentials. A 429 pauses the affected provider. Always check the status, page count and incomplete batches in `质量监控.json`.

The calendar window includes the run year and four preceding years. Each school retains its DBLP ledger and adds `works_YYYY_YYYY.jsonl`. Each row is a faculty ID and a work ID with source-level evidence. The ledger keeps separate statuses for publication evidence, preprints and unresolved types. Research themes inferred from titles require at least two matching works. A mixed-source total measures retrieved records. It can include distinct conference and journal versions with different identifiers. It cannot establish an author's complete output or peer review status.

* OpenAlex requires a supported author identity and an explicit byline. Additional corroboration uses a byline institution, matching DOI or long title from a separate source, or repeated collaboration with directly supported papers. Unresolved papers and suspected mixed author-level counts are withheld. Inspect `refresh.works_for_review` and `citation_review`.
* Semantic Scholar uses confirmed author IDs and paper bylines. The crawler checks linked authors before attempting the public paper endpoint. ORCID records require a matching name with a supported identifier or employer. Personal-site links stay within the verified site and must have a named byline and a single supported year.
* The MySQL and frontend importers prefer the multi-source ledger, with legacy DBLP fallback. The existing relational key column accepts DBLP keys or a namespaced `work:` ID. Use the source URL and `faculty_publications.source_metadata` to identify the provider. For published-only counts filter the JSON kind to `published`. The offline search has separate filters.
* Dated recruitment notices include historical and closed notices. Undated application guidance and visiting policies keep their original language and URLs in `admissions.guidance`. Check the actual term, student type, program and contact restrictions before reaching out.

Use the Python data update test suite from this directory with `python -m unittest discover -s tests`. Build a portable release using `python3 build_bundle.py --code-only`.

## Name collisions, link review and missing works

The current university roster is the population. The crawler keeps DBLP numeric suffixes in the bibliographic join and handles alternate names on CSRankings records with matching institutional and stable-ID evidence. An author ID with conflicting school owners cannot support a new assignment. Inspect the profile's `refresh.bibliographic_name` and `refresh.dblp_identity` together. The raw byline is checked separately from the canonical author name.

For unresolved records the crawler checks public ORCID employment, DOI links, structured personal bibliographies and bounded lists of candidate author IDs. Multiple matching author profiles are never added together. Separate work-level corroboration is required for a split profile. The per-paper evidence fields describe the source, corroboration, institutional or coauthor identifiers, and page-level citations. Nonunique and incomplete author searches are recorded separately from successful matches.

Recent papers and lifetime citation histories can disagree. Reviews cover disconnected authorship clusters and unusual career histories. The latter screen withholds the total when the observed span reaches 55 years across at least 12 institutions and the school's observed years cover less than one third of the span. Single-year name-only matches with three or more concurrent institutions and no corroborated works are also withheld. These are conservative review heuristics. A review flag cannot establish that two people were merged.

The group parser reads named student cards and lists, respecting alumni sections and preserving current/former conflicts in `group.membership_review`. Application guidance from a lab is scoped as lab guidance. It cannot independently establish a dated offer from an individual. Personal page review resolves explicitly announced moves, examines final destinations and removes duplicate university profile URLs. Inspect `refresh.homepage_check` to see what changed.

Fresh runs and provider budgets remain separate. Every `--fresh` invocation creates new local storage. Free public endpoints may throttle or return partial results. Revalidate source dates, author-level counts, coverage and conflicts before drawing comparisons.

## Version families and attribution checks

The author register keeps a separate discovery index for names with omitted middle names. That index cannot establish an identity by itself. The join still needs an individual URL, an author identifier or independent evidence of employment. The works path can use publisher metadata from Crossref for unresolved records. A match requires the named author's own affiliation or verified ORCID. A coauthor's address cannot fill this field. The public endpoint is queried serially and a 403 or 429 stops new requests for that source.

The multi-source ledger groups identifiers and corresponding editions. A publication from a different formal DOI can join the same family only with independent overlap in the byline, a long matching title and nearby dates. Other versions remain separate. Retain the original DBLP ledger for venue or publication-level accounting. In the works ledger, inspect `versions`, `merge_reasons`, the original source identifiers in `evidence`, and `linked_version` when the best available URL is a preprint or a bibliography. The SQL importer preserves these fields on the faculty-work association. Family counts can go down after improving duplicate resolution.

A total belongs to its provider. A split candidate needs at least two independent works plus a qualifying byline and the correct institution to receive an author total. Matching papers on multiple profiles stay separate from the totals. An OpenAlex observation includes an `evidence.work_check` when checked. The distinct title count in that check is a lower bound on corroboration. It cannot establish a complete lifetime publication list. Inspect `citation_review` and the per-provider diagnostics for withheld totals, incomplete pages, quota stops and conflicts. When a scan is incomplete, the absence of overlapping works does not by itself cause a new negative match.

Install the dependencies from `requirements.txt` in a Python 3.10+ environment. Run `python -m unittest discover -s tests` from this directory before publishing. A cold collection can take tens of minutes. Store the output outside the source tree, keep keys in environment variables or private files, and verify the release before importing it. A fresh collection never seeds its faculty data from a past database. It may reuse HTTP responses and provider pages already collected during that same invocation.

For a remaining DBLP gap, a differently spelled given name may be considered when the same school's current CSRankings entries share a personal URL and a valid ORCID or Scholar ID. A nickname or shared surname alone is insufficient. A second pass checks the returned PID against independent profile links, institutional text, author IDs or matching publications. The same PID cannot be newly assigned to multiple faculty. Inspect `refresh.secondary_dblp_identity` for the decision. Conflicting identifiers are flagged and cannot supply an OpenAlex total without additional work evidence.

### UNC 生物学目录预览

若导师主页返回 403，保留暂停标记。在 data_update 目录下运行
`python -m biology.unc_preview <批次中的目录索引路径> <批次路径>/profiles/cache/unc <新输出路径>`。
该命令只读取本地目录及缓存。姓名核验通过的主页可补充个人信息，其余记录标记为
`directory_only`。预览单独导出，不写数据库，也不计入全量批次的主页覆盖率。
