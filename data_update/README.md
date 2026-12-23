# Faculty data updates

The crawler verifies appointments from the official directories of 30 U.S. computer science programs. It corroborates affiliations with CSRankings, checks public recruitment notices and named profiles, and indexes confirmed DBLP authors. Source failures and coverage gaps are recorded in each release. A failed lookup during an incremental run can retain the last verified observation.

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
