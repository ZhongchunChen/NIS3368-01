# Faculty data updates

The crawler verifies appointments across 30 U.S. computer science programs. It publishes school archives, faculty dossiers, a change report and an offline search page.

Use Python 3.10 or later. Import the verified baseline from a current or legacy portable bundle before the first refresh.

```sh
./data_update/refresh-faculty init --from-bundle /path/to/faculty-refresh.pyz
./data_update/refresh-faculty run
./data_update/refresh-faculty verify
```

The launcher sets up the crawler dependencies in a virtual environment. Verified releases appear under `faculty_data/history/latest/`. Published archive names and field names still match the existing frontend and MySQL importers. The first full DBLP download is roughly 1.1 GB.

On macOS, preview or install the host crawler's launchd schedule.

```sh
./data_update/refresh-faculty schedule preview
./data_update/refresh-faculty schedule install
```

Use `python3 data_update/build_bundle.py` to build a portable `faculty-refresh.pyz` from the crawler and its verified baseline.
