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

## Run with Docker Compose

From the repository root:

```sh
docker compose up -d --build data-update
docker compose logs -f data-update
```

The worker starts the crawl every day at **23:59 Asia/Shanghai** and imports the verified release into MySQL. A crawl can finish after midnight. The snapshot date is the local date on which verification began. If a pull or import fails, the worker retries after five minutes. An unpublished crawl leaves the previous release intact. A published release that was not yet committed to MySQL is retried from disk. After an outage, the scheduler catches up the most recent missed daily run.

To start a first run immediately, or to reimport an existing release:

```sh
docker compose run --rm data-update run
docker compose run --rm data-update sync
```

The first run can start from the official directories without a historical bundle. It initializes the 30-school scope from the [2024 graduate computer science ranking table](https://www.forwardpathway.us/us-colleges-ranking/science-grad-computer-science/2024), records only verified appointments, and leaves unavailable fields empty. A school with no verified appointments appears in the coverage report. Later runs reuse the previous version's audited appointment records. The first DBLP download is roughly 1.1 GB.

The Compose volume `faculty_data` holds the HTTP and DBLP cache, completed releases and update journal. For access from the host, create a local directory and set `FACULTY_DATA_DIR=./faculty_data`, `FACULTY_DATA_UID` and `FACULTY_DATA_GID` to its owner's numeric IDs in `.env`. If a previous snapshot and its appointment audit are available, place the snapshot directory `美国CS研究生Top30/` and the sibling `核验状态.json.gz` at the root of the volume. The worker reads both on the first run.

MySQL retains historical dates and merges repeated imports of the same date by existing unique keys. Research evidence and admissions notices are compared by content, so reordering a list does not add duplicates. A newer snapshot remains a distinct observation. See [the database import contract](../database/README.md).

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
