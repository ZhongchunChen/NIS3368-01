"""Offline UNC directory preview. Never changes profile gates or the pause marker."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from biology.profiles import NAMES, appointment, candidates, export, parse, verify
from cs30.net import writejson


def build(directory, cache, dest):
    listing = directory / "unc.jsonl"
    day = datetime.fromtimestamp(listing.stat().st_mtime, timezone(timedelta(hours=8))).date().isoformat()
    records = candidates(directory, "unc")
    expected = json.loads((directory / "report.json").read_text(encoding="utf8"))["unc"]
    if type(expected) is not int or expected != len(records):
        raise ValueError("UNC directory count mismatch")
    rows, papers = [], []
    matched = 0
    for record in records:
        if record["source"] != "https://bio.unc.edu/people/faculty/":
            raise ValueError("Unexpected UNC directory source")
        page = cache / (record["directory_id"] + ".html")
        row = None
        if page.is_file():
            row, works, _ = parse(record, page, NAMES)
            if row:
                matched += 1
                papers.extend(works)
        if not row:
            row = appointment(record, NAMES, day, record.get("listing_detail"), "directory_only")
        rows.append(row)
    verify(rows, papers)
    dest.mkdir(parents=True, exist_ok=False)
    export(dest / "unc", dict(faculty=rows, publications=papers))
    manifest = dict(schema="biology-v3", discipline="bio", stage="directory_preview",
                    observed_on=day, schools=["unc"], matched=matched,
                    directory_only=len(rows) - matched)
    writejson(dest / "manifest.json", manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    print(build(args.directory, args.cache, args.dest))
