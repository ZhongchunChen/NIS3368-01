"""Build an immutable v2 projection from a verified complete archive, never an upsert union."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys
from collections import defaultdict

from database.init_mysql import load_snapshot
from frontend.import_faculty import public_profile


def build(source):
    day, years, manifest, tables = load_snapshot(source)
    schools = {s["school_key"]: s for s in manifest["schools"]}
    canonical = {k: dict(year=y, title=t, venue=v, url=u, dblp_key=k)
                 for _, k, y, t, v, u in tables["publications"]}
    grouped = defaultdict(list)
    for _, fid, key, raw in tables["faculty_publications"]:
        work = dict(json.loads(raw) if raw else canonical[key], work_id=key)
        grouped[fid].append(work)
    entries = []
    for row in tables["faculty"]:
        profile = json.loads(row[-1])
        if profile.get("mock"):
            raise ValueError("mock profile in release archive")
        school = schools[profile["school_key"]]
        works = grouped[profile["id"]]
        entries.append(project(profile, school, works, years))
    if not entries:
        raise ValueError("empty projection")
    return dict(snapshotDate=day, firstYear=years[0], lastYear=years[1],
                rankingVersion="cs-v2.0", entries=sorted(entries, key=lambda e: e["appointmentId"]))


def project(profile, school, works, years):
    multi = "unified_author_work_rows" in school
    counts = defaultdict(int)
    seen = set()
    for work in works:
        if work["work_id"] in seen or not years[0] <= work["year"] <= years[1]:
            raise ValueError("invalid work association")
        seen.add(work["work_id"])
        if multi and (not work.get("evidence") or work.get("kind") not in {"published", "other", "preprint"}):
            raise ValueError("invalid evidence")
        if not multi or work["kind"] == "published":
            counts[work["year"]] += 1
    advisor = public_profile(profile, school, works, *years)
    # A named intake term is usable. Academic cycles and undated guidance
    # deliberately remain outside entry-year scoring.
    notices = (profile.get("admissions") or {}).get("verified_notices", [])
    for notice, original in zip(advisor["admissions"], (n for n in notices if type(n.get("year")) is int)):
        if (not notice["yearBasis"] and original.get("method") == "dated_first_party_statement"
                and re.fullmatch(r"(Fall|Spring|Summer|Winter|Intake) " + str(notice["year"]),
                                 original.get("term_label") or "", re.I)):
            notice["yearBasis"] = "entry"
    for p, work in zip(advisor["papers"], sorted(works, key=lambda x: (-x["year"], x["work_id"]))):
        p["workId"] = work["work_id"]
    text = advisor.pop("searchEvidence")
    fields = advisor.pop("languages")[1:]
    for key in ("tags", "outreach", "recentPublications"):
        advisor.pop(key)
    known = advisor["publications"] is not None
    advisor["publications"] = sum(counts.values()) if known else None
    return dict(appointmentId="cs__" + profile["id"], disciplineId="cs", advisor=advisor,
                officialTitle=(profile.get("title") or {}).get("value") or "",
                schoolKey=profile["school_key"], schoolRank=school["rank"], fields=fields,
                annual=dict(counts), multi=multi, research=text[:2400])


def canonical_bytes(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > 128 << 20:
        raise ValueError("projection too large")
    return raw


def encode(data):
    blob = gzip.compress(canonical_bytes(data), mtime=0)
    return hashlib.sha256(blob).hexdigest(), blob


def activate(key):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("invalid release id")
    return f"""INSERT INTO active_release(slot,release_id)
 SELECT 1,release_id FROM data_releases WHERE release_id='{key}' AND SHA2(projection,256)=projection_checksum
 ON DUPLICATE KEY UPDATE release_id='{key}', activated_at=CURRENT_TIMESTAMP;
SELECT release_id FROM active_release WHERE slot=1;"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--activate")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--math-snapshot", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.activate:
        print(activate(args.activate))
        return
    if not ((args.source or args.math_snapshot) and args.output and re.fullmatch("[a-z0-9_-]{1,64}", args.revision or "")):
        parser.error("provide --source or --math-snapshot, --revision and --output")
    data = build(args.source) if args.source else None
    math_col = math_value = ""
    if args.math_snapshot:
        from database.math_release import combine
        data = combine(data, args.math_snapshot)
        math_col = ",math_snapshot_id"
        math_value = ",'" + data["sources"]["math"]["snapshotId"] + "'"
    cs_date = "'" + data["snapshotDate"] + "'" if args.source else "NULL"
    checksum, blob = encode(data)
    key = hashlib.sha256(canonical_bytes(data) + args.revision.encode()).hexdigest()[:32]
    with args.output.open("x") as out:
        json.dump(dict(releaseId=key, batchRevision=args.revision, **data), out, ensure_ascii=False)
    print(f"""INSERT INTO data_releases
 (release_id,snapshot_date,batch_revision,ranking_version,index_collection,projection_checksum,projection{math_col})
 VALUES ('{key}',{cs_date},'{args.revision}','{data["rankingVersion"]}','jl_{key}','{checksum}',X'{blob.hex()}'{math_value});""")
    print(key, file=sys.stderr)


if __name__ == "__main__":
    main()
