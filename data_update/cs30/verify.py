"""Validate agreement between every released file and the offline website."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from zipfile import ZipFile

from .engine import TITLE
from .formatting import counts, filename
from .release import field_coverage, search_entry


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_enrichment(person, year):
    rid = person["id"]
    group = person["group"]
    gs = person["google_scholar"]
    check = gs["check"]
    require(check["checked_at"] and check["status"], "Missing Scholar check status for " + rid)
    if gs["total_citations"] is not None:
        require(
            type(gs["total_citations"]) is int and gs["total_citations"] >= 0 and gs["observed_at"] and gs["url"],
            "Scholar citation count lacks source or date for " + rid,
        )
    if check["status"] == "verified":
        require(
            check.get("metric") == "Citations / All"
            and check.get("profile_name")
            and check.get("source")
            and gs["total_citations"] is not None,
            "Invalid Scholar citation evidence for " + rid,
        )
    evidence = group["evidence_check"]
    require(
        evidence["checked_at"]
        and evidence["alumni_status"]
        and evidence["demographics_status"]
        and isinstance(evidence["sources"], dict),
        "Missing research group check status for " + rid,
    )
    for a in group["alumni_profiles"]:
        require(
            a["name"]
            and a["status"]
            and a["roster_evidence"]
            and all(e["source"] and e["quote"] for e in a["roster_evidence"]),
            "Missing alumni roster source for " + rid,
        )
        if a.get("experiences"):
            require(
                a.get("profile")
                and a.get("evidence_observed_at")
                and all(e["source"] and e["quote"] and e["kind"] for e in a["experiences"]),
                "Missing alumni career source for " + rid,
            )
    series = group["asian_student_papers_by_year"]
    require(set(series) == {str(y) for y in range(year - 4, year + 1)}, "Invalid research group statistics year range for " + rid)
    for kind, data in [("students", group["asian_student_headcount"]), *(("papers", v) for v in series.values())]:
        if data is None:
            continue
        require(data["sources"], "Missing research group statistics source for " + rid)
        if data["status"] == "published_aggregate":
            require(
                any(
                    o["metric"] == kind
                    and o["year"] == data["year"]
                    and o["count"] == data["count"]
                    and o["source"] in data["sources"]
                    and o["quote"]
                    for o in group["demographic_observations"]
                ),
                "Research group figure lacks source evidence for " + rid,
            )


def verify(folder):
    root = folder / TITLE
    reg = json.loads((root / "覆盖与来源.json").read_bytes())
    schools = reg["schools"]
    require(len(schools) == len({s["school_key"] for s in schools}) == 30, "Invalid school count or identifiers")
    packages = root / "分校压缩包"
    require({p.name for p in packages.glob("*.zip")} == {s["package"] for s in schools}, "School archive set does not match the manifest")
    html = (root / "导师检索.html").read_text()
    blocks = dict(re.findall(r'<script type="application/octet-stream" id="([^"]+)">([^<]+)</script>', html))

    def unpack(key):
        return json.loads(gzip.decompress(base64.b64decode(blocks.pop(key), validate=True)))

    index = unpack("compressed")
    search = {p["id"]: p for p in index["people"]}
    display = {s["school_key"]: s for s in index["schools"]}
    require(len(search) == len(index["people"]), "Duplicate faculty IDs in the search index")
    n = wcount = 0
    seen = set()
    papers = set()
    coverage_totals = Counter()
    status_counts = defaultdict(Counter)
    for sc in schools:
        k = sc["school_key"]
        details = unpack("full-" + k)
        require(
            display[k]["coverage"] == sc["coverage"]
            and display[k]["appointment_review"] == sc["appointment_review"],
            "School counts differ from the search index for " + k,
        )
        with ZipFile(packages / sc["package"]) as z:
            require(z.testzip() is None, "School archive failed its CRC check for " + k)
            members = set(z.namelist())
            require(len(members) == len(z.namelist()), "School archive contains duplicate members for " + k)
            for f in (
                "README.md",
                "faculty.jsonl",
                "coverage.json",
                "csrankings_coverage.json",
                "sources.json",
                "programs.json",
            ):
                require(f in members, "Missing archive member " + f)
            require(json.loads(z.read("coverage.json")) == sc, "Coverage differs from the manifest for " + k)
            require(json.loads(z.read("programs.json")) == sc["programs"], "Program routes differ from the manifest for " + k)
            require(json.loads(z.read("sources.json")) == reg["sources"], "Sources differ from the manifest for " + k)
            ledger = [f for f in members if re.fullmatch(r"publications_\d{4}_\d{4}\.jsonl", f)]
            require(len(ledger) == 1, "Unexpected publication ledger count for " + k)
            y0, y1 = map(int, re.findall(r"\d{4}", ledger[0]))
            require(y1 - y0 == 4 and y1 == int(reg["as_of"][:4]), "Invalid publication window for " + k)
            people = [json.loads(row) for row in z.read("faculty.jsonl").splitlines()]
            require(counts(people) == sc["coverage"], "Field coverage counts differ for " + k)
            for field, value in field_coverage(sc["coverage"], {k: {p["id"]: p for p in people}}).items():
                if isinstance(value, dict):
                    status_counts[field].update(value)
                else:
                    coverage_totals[field] += value
            ids = {p["id"] for p in people}
            require(len(ids) == len(people) and ids == set(details) and not seen & ids, "Faculty record identifiers differ for " + k)
            by_id = defaultdict(list)
            pairs = set()
            for w in map(json.loads, z.read(ledger[0]).splitlines()):
                rid = w["faculty_id"]
                key = w["dblp_key"]
                require(
                    rid in ids and y0 <= w["year"] <= y1 and (rid, key) not in pairs,
                    "Orphaned, duplicate or out-of-window publication row for " + k,
                )
                pairs.add((rid, key))
                by_id[rid].append(w)
                papers.add(key)
            require(len(pairs) == sc["recent_author_work_rows"], "Publication row count differs for " + k)
            wcount += len(pairs)
            expected_files = set()
            for p in people:
                rid = p["id"]
                verify_enrichment(p, y1)
                path = filename(p)
                md = path + ".md"
                j = path + ".json"
                expected_files.update([md, j])
                require(
                    p["school_key"] == k
                    and p["current_appointment"]["status"] == "current"
                    and p["current_appointment"]["source"],
                    "Missing evidence of a current appointment for " + rid,
                )
                require(
                    details[rid] == [p, z.read(md).decode()] and json.loads(z.read(j)) == p,
                    "Index, dossier and school roster differ for " + rid,
                )
                require(search[rid] == search_entry(p, by_id[rid]), "Search index entry differs for " + rid)
                if p.get("dblp"):
                    annual = Counter(w["year"] for w in by_id[rid])
                    require(
                        all(annual[y] == p["dblp"]["annual"].get(str(y), 0) for y in range(y0, y1 + 1)),
                        "Annual publication count differs for " + rid,
                    )
            require({f for f in members if f.startswith("people/")} == expected_files, "Unexpected or missing faculty dossier for " + k)
            seen.update(ids)
            n += len(people)
        require(
            sc["csrankings_distinct_names_matched"] + sc["csrankings_unresolved"]
            == sc["csrankings_reference_people"],
            "CSRankings coverage totals differ for " + k,
        )
    require(not blocks and set(search) == seen, "Embedded faculty record count differs")
    require(
        n == reg["totals"]["personnel"] == reg["appointment_review"]["kept"]
        and wcount == reg["totals"]["recent_author_work_rows"]
        and len(papers) == reg["totals"]["distinct_recent_dblp_works_across_schools"],
        "Manifest totals differ from the release contents",
    )
    files = {str(p.relative_to(folder)): p for p in root.rglob("*") if p.is_file()}
    with ZipFile(folder / (TITLE + "-完整资料.zip")) as archive:
        require(
            set(archive.namelist()) == set(files) and len(archive.namelist()) == len(files), "Complete archive members differ from the release contents"
        )
        for key, path in files.items():
            require(
                hashlib.sha256(archive.read(key)).digest() == hashlib.sha256(path.read_bytes()).digest(),
                "Complete archive members differ from the release contents " + key,
            )
    state = json.loads(gzip.decompress((folder / "核验状态.json.gz").read_bytes()))
    require(
        {rid for st in state.values() for rid, v in st["decisions"].items() if v["result"] == "keep"} == seen,
        "The next baseline does not match published faculty records",
    )
    changes = json.loads((folder / "变更.json").read_bytes())
    require(
        changes["faculty_count"] == n
        and changes["event_counts"] == dict(Counter(x["type"] for x in changes["events"])),
        "Change report counts differ",
    )
    require(
        changes["field_coverage"] == {**coverage_totals, **{k: dict(v) for k, v in status_counts.items()}},
        "Field coverage totals differ from the faculty records",
    )
    return dict(
        schools=len(schools),
        faculty=n,
        author_work_records=wcount,
        distinct_works=len(papers),
        archives=len(schools) + 1,
    )
