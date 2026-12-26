"""Project one verified math pilot snapshot without touching mutable current pointers."""
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
import hashlib
import json
import re

from data_update.math_pilot.bibliography import PILOT_METHOD
from data_update.math_pilot.pipeline import check
from frontend.import_faculty import clean, https_url


def project_math(payload):
    check(payload)
    day = date.fromisoformat(payload["as_of"])
    first, last = payload["year_from"], payload["year_to"]
    if (first, last) != (day.year - 7, day.year - 1) or payload["method_version"] != PILOT_METHOD:
        raise ValueError("unsupported math method or years")
    programs = {p["program_key"]: p for p in payload["programs"]}
    people = {p["person_key"]: p for p in payload["people"]}
    if len(programs) != len(payload["programs"]) or len(people) != len(payload["people"]):
        raise ValueError("duplicate program or person")
    works = {w["work_key"]: w for w in payload["works"]}
    if not works or not payload["appointments"]:
        raise ValueError("empty math snapshot")
    core = {(a["school_key"], a["person_key"]) for a in payload["appointments"] if a["roster_role"] == "core"}
    credits = defaultdict(dict)
    positions = set()
    for author in payload["authorships"]:
        key = author["work_key"]
        pos = (key, author["byline_position"])
        if pos in positions or not 1 <= pos[1] <= works[key]["author_count"]:
            raise ValueError("invalid authorship position")
        positions.add(pos)
        for school, person in author["pilot_matches"].items():
            owner = (school, person)
            affiliations = set(author["affiliations"])
            if (owner not in core or key in credits[owner] or not affiliations
                    or not author["openalex_author_id"]):
                raise ValueError("invalid attribution")
            credits[owner][key] = Fraction(1, works[key]["author_count"] * len(affiliations))

    topics = defaultdict(set)
    for row in payload["work_topics"]:
        if row["primary_topic"]:
            taxonomy = row["taxonomy"]
            label = row["topic_code"] if taxonomy.startswith("MSC") else row["topic_name"]
            if label:
                topics[row["work_key"]].add(f"{taxonomy} {clean(label, 100)}")
    entries = []
    for a in payload["appointments"]:
        program = programs[a["program_key"]]
        person = a["person_key"]
        school = program["school_key"]
        if school != a["school_key"] or not re.fullmatch("[a-z0-9_-]{1,64}", school):
            raise ValueError("inconsistent appointment school")
        if program["track"] not in ("applied", "pure") or program["delivery"] not in ("campus", "online"):
            raise ValueError("unsupported math program")
        degree = {"PhD": "phd", "PhD/ScD": "phd", "MS": "ms"}[program["degree"]]
        ident = hashlib.sha256(json.dumps([program["program_key"], person]).encode()).hexdigest()
        name = clean(people[person]["name"], 180)
        if not name:
            raise ValueError("empty name")
        attributed = credits.get((school, person), {}) if a["roster_role"] == "core" else {}
        annual, fractional, papers, fields = Counter(), defaultdict(Fraction), [], set()
        for key, value in attributed.items():
            w = works[key]
            year = w["publication_year"]
            annual[year] += 1
            fractional[year] += value
            fields.update(topics[key])
            url = "https://openalex.org/" + w["openalex_id"]
            papers.append(dict(workId=key, title=clean(w["title"]), year=year,
                               url=https_url(url), kind="published"))
        papers.sort(key=lambda p: (-p["year"], p["workId"]))
        interests = [clean(i["label"]) for i in a["research_interests"] if clean(i["label"])]
        research = " · ".join(dict.fromkeys(interests + sorted(fields)))
        profile = https_url(a["profile_url"])
        pages = payload["quality"]["schools"][school]["work_pages"]
        complete = {p["year"] for p in pages if p["complete"]} == set(range(first, last + 1))
        advisor = dict(id=ident, name=name, initials="".join(n[0] for n in name.split()[:2]).upper(),
                       school=clean(program["school_name"]), majors=["数学"], region="美国",
                       directions=research[:400] or "未收录研究方向",
                       academicField=(interests or [program["program_name"]])[0],
                       publications=len(papers) or None, citations=None, citationObservedAt="",
                       paper=papers[0]["title"] if papers else "", paperYear=papers[0]["year"] if papers else None,
                       papers=papers[:5], admissions=[], hasProfile=bool(profile), officialProfile=profile)
        math = dict(programKey=program["program_key"], programName=clean(program["program_name"]),
                    degree=degree, track=program["track"], delivery=program["delivery"],
                    role=a["roster_role"], eligibility=a["advisor_eligibility"],
                    recruitment=a["current_recruitment"], sourceUrl=https_url(a["source_url"]),
                    admissionsUrl=https_url(program["admissions_url"]),
                    scope="openalex_query_complete" if complete else "openalex_sample",
                    annualCredit={y: float(v) for y, v in fractional.items()})
        entries.append(dict(appointmentId="math__"+ident, personId="math:"+person, disciplineId="math",
                            schoolKey=school, officialTitle=clean(a["title"]), fields=sorted(fields),
                            advisor=advisor, research=research[:2400], annual=dict(annual), math=math))
    return dict(snapshotId=payload["snapshot_id"], snapshotDate=day.isoformat(),
                firstYear=first, lastYear=last), sorted(entries, key=lambda e: e["appointmentId"])


def combine(cs, path):
    info, entries = project_math(json.loads(path.read_text(encoding="utf-8")))
    data = dict(cs) if cs else {k: info[k] for k in ("snapshotDate", "firstYear", "lastYear")}
    data["rankingVersion"] = "multi-v2.1"
    data["sources"] = {"math": info}
    if cs:
        data["sources"]["cs"] = {k: cs[k] for k in ("snapshotDate", "firstYear", "lastYear")}
    data["entries"] = data.get("entries", []) + entries
    return data
