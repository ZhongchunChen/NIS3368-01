"""Compare the deliverable's external file layout and mandatory schema with an earlier release."""

import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

from .engine import TITLE
from .faculty import blank
from .formatting import filename


def demand(value, msg):
    if not value:
        raise ValueError("Previous release compatibility check failed: " + msg)


def compatibility(folder, baseline, *, direct=True):
    root = folder / TITLE
    if not (baseline / "覆盖与来源.json").is_file():
        raise ValueError("The baseline must be an extracted release containing 覆盖与来源.json")
    old = json.loads((baseline / "覆盖与来源.json").read_bytes())
    new = json.loads((root / "覆盖与来源.json").read_bytes())
    old_map = {x["school_key"]: x["package"] for x in old["schools"]}
    new_map = {x["school_key"]: x["package"] for x in new["schools"]}
    demand(old_map == new_map and len(old_map) == 30, "School archive filenames or school scope changed")
    totals = dict(
        school_packages=0, retained_faculty_files=0, added_faculty=0, removed_faculty=0, legacy_attachments=0
    )
    added = set()
    removed = set()
    contract = blank("school", {"name": "School"}, "Faculty Member", "2000-01-01")
    contract["current_appointment"] = dict.fromkeys(
        ("as_of", "status", "title", "quote", "source", "school", "method", "corroborating_sources")
    )
    for k, package in old_map.items():
        with ZipFile(baseline / "分校压缩包" / package) as a, ZipFile(root / "分校压缩包" / package) as b:

            def normal(members):
                return {
                    re.sub(r"^publications_\d{4}_\d{4}\.jsonl$", "publications_WINDOW.jsonl", s)
                    for s in members
                    if not s.startswith("people/")
                }

            demand(normal(a.namelist()) <= normal(b.namelist()), package + " is missing existing school archive files")
            for member in ("coverage.json", "programs.json", "sources.json", "csrankings_coverage.json"):
                left = json.loads(a.read(member))
                right = json.loads(b.read(member))
                demand(type(left) is type(right), package + " has a different data container for " + member)
                if isinstance(left, dict):
                    demand(left.keys() <= right.keys(), package + " is missing existing fields in " + member)
            prior = {p["id"]: p for p in map(json.loads, a.read("faculty.jsonl").splitlines())}
            current = {p["id"]: p for p in map(json.loads, b.read("faculty.jsonl").splitlines())}
            if old.get("initialized_from") != "official_faculty_directories":
                demand(bool(prior) and bool(current), package + " has an empty faculty roster")
            for rid in prior.keys() & current.keys():
                demand(filename(prior[rid]) == filename(current[rid]), rid + " has a changed dossier path")
            for section in (None, "group", "admissions", "google_scholar", "current_appointment"):

                def sub(p):
                    return p[section] if section else p

                keys = set(sub(contract))
                demand(
                    all(keys <= sub(p).keys() for p in prior.values()),
                    package + " has an incompatible baseline schema for " + str(section),
                )
                demand(
                    all(keys <= sub(p).keys() for p in current.values()),
                    package + " has a missing required faculty field in " + str(section),
                )
            added.update(current.keys() - prior.keys())
            removed.update(prior.keys() - current.keys())
            totals["retained_faculty_files"] += 2 * len(current.keys() & prior.keys())
            totals["school_packages"] += 1
            totals["legacy_attachments"] += sum(f.startswith("group-evidence/") for f in a.namelist())
    legacy_paths = {
        p.relative_to(baseline).as_posix()
        for p in baseline.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(baseline).parts)
    }
    with ZipFile(folder / (TITLE + "-完整资料.zip")) as pack:
        demand(all(TITLE + "/" + path in pack.namelist() for path in legacy_paths), "The complete archive is missing previous directory members")
    totals["change_log_compared"] = direct
    if direct:
        events = json.loads((folder / "变更.json").read_bytes())["events"]
        demand(
            added == {e["id"] for e in events if e["type"] == "first_verified_in_directory"},
            "Added faculty do not match the reported changes",
        )
        demand(removed == {e["id"] for e in events if e["type"] == "appointment_ended"}, "Removed faculty do not match the reported changes")
    totals.update(
        added_faculty=len(added), removed_faculty=len(removed), legacy_complete_archive_files=len(legacy_paths)
    )
    return totals


def verify_reference(folder, baseline):
    # Change events describe exactly one update. A historical reference still supports a format comparison.
    receipt = json.loads((folder / "发布校验.json").read_bytes())
    reference = baseline / "覆盖与来源.json"
    stamp = receipt.get("baseline_index_sha256")
    if not stamp and receipt.get("baseline"):
        previous = Path(receipt["baseline"]) / "覆盖与来源.json"
        stamp = hashlib.sha256(previous.read_bytes()).hexdigest() if previous.is_file() else None
    return compatibility(
        folder, baseline, direct=bool(stamp and stamp == hashlib.sha256(reference.read_bytes()).hexdigest())
    )
