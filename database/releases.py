"""Build an immutable v2 projection from a verified complete archive, never an upsert union."""
import gzip
import hashlib
import json
import re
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
