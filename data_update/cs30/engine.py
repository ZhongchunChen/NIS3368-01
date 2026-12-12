from __future__ import annotations

import gzip
import json
import re
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from pathlib import Path

from .bibliography import bibliography
from .evidence import names_for, normname
from .faculty import directory_plan, query_person
from .watch import urls_for

TITLE = "美国CS研究生Top30"
CODE = Path(__file__).resolve().parent.parent


def dataset(root):
    reg = json.loads((root / "覆盖与来源.json").read_text())
    people = {}
    works = {}
    if len(reg.get("schools", [])) != 30:
        raise ValueError("Expected a 30-school baseline")
    for sc in reg["schools"]:
        k = sc["school_key"]
        papers = defaultdict(list)
        with zipfile.ZipFile(root / "分校压缩包" / sc["package"]) as z:
            people[k] = {p["id"]: p for p in map(json.loads, z.read("faculty.jsonl").splitlines())}
            ledger = next(n for n in z.namelist() if re.fullmatch(r"publications_\d{4}_\d{4}\.jsonl", n))
            for w in map(json.loads, z.read(ledger).splitlines()):
                papers[w["faculty_id"]].append(w)
            works[k] = papers
    return reg, people, works


def read_state(root):
    persisted = root.resolve().parent / "核验状态.json.gz"
    for path in (
        persisted,
        CODE / "initial-audit.json.gz",
        CODE / "baseline" / "核验状态.json.gz",
        CODE / "初始核验.json.gz",
        CODE / "基线" / "核验状态.json.gz",
    ):
        if path.is_file():
            return json.loads(gzip.decompress(path.read_bytes()))
    raise ValueError("No appointment audit accompanies this snapshot. Import its matching bundle with init --from-bundle.")


def scan(schools, people, rosters, pages, refs, state, client, workers, day):
    jobs_by_school = []
    owner_count = Counter()
    result = {k: {} for k in schools}
    events = []
    review = []
    pids = {}
    metrics = {k: Counter() for k in schools}
    for records in people.values():
        for p in records.values():
            owner_count.update(urls_for(p).keys())
    for k, school in schools.items():
        school_jobs = []
        images = defaultdict(set)
        for row in rosters[k]:
            if row.get("portrait"):
                images[row["portrait"]].add(normname(row["name"]))
        cards = [{**r, "portrait": None} if len(images.get(r.get("portrait"), ())) > 1 else r for r in rosters[k]]
        grouped, candidates, uncertain = directory_plan(
            k, school, people[k], cards, refs.get(k, []), state[k], day
        )
        review.extend(dict(school=k, **entry) for entry in uncertain)
        metrics[k].update(
            existing=len(people[k]),
            new_candidates=len(candidates),
            directory_rows=len(rosters[k]),
            directory_pages=len(pages[k]),
            directory_page_errors=sum(bool(x.get("error")) for x in pages[k]),
        )
        for rid, p in {**people[k], **candidates}.items():
            school_jobs.append(
                (p, grouped[rid], rid in candidates, school, state[k], owner_count, client, day, int(day[:4]))
            )
        jobs_by_school.append(school_jobs)
    # Interleave schools so per-domain request limits do not stall the whole pool.
    jobs = [job for group in zip_longest(*jobs_by_school) for job in group if job is not None]
    completed = 0
    with ThreadPoolExecutor(workers) as pool:
        for job, (record, changes, flags, counts, pid) in zip(jobs, pool.map(query_person, jobs)):
            p = job[0]
            rid = p["id"]
            k = p["school_key"]
            events.extend(c for c in changes if record or c["type"] == "appointment_ended")
            review += flags
            metrics[k].update(counts)
            if record:
                result[k][rid] = record
                if pid:
                    pids[rid] = pid
                if record["refresh"]["named_profile_pages"]:
                    metrics[k]["people_with_read_pages"] += 1
                if record["refresh"]["official_directory_seen"]:
                    metrics[k]["people_observed_in_directory"] += 1
            completed += 1
            if completed % 600 == 0:
                print("Verified named faculty profiles", completed, "/", len(jobs), flush=True)
    return result, events, review, pids, metrics


def update_papers(people, oldworks, linked, cache, day, events, review, metrics):
    from .topics import trends

    year = int(day[:4])
    work = {}
    owners = Counter(
        (r["dblp"] or {}).get("pid") or linked.get(r["id"]) for ps in people.values() for r in ps.values()
    )
    wanted = {r["dblp"]["pid"] for pp in people.values() for r in pp.values() if r["dblp"]} | set(linked.values())
    error = None
    try:
        db, source = bibliography(cache, wanted, year)
    except Exception as e:
        db = {}
        source = {}
        error = type(e).__name__ + ": " + str(e)[:180]
    for k, records in people.items():
        ledger = []
        for rid, p in records.items():
            old = oldworks[k].get(rid, [])
            pid = (p["dblp"] or {}).get("pid") or linked.get(rid)
            a = db.get(pid)
            old_by_key = {w["dblp_key"]: w for w in old if year - 4 <= w["year"] <= year}
            baseline = p.get("dblp")
            bad_new = (
                not baseline
                and a
                and "unavailable" not in a
                and (owners[pid] > 1 or normname(a["author_name"]) not in {normname(n) for n in names_for(p)})
            )
            suspect_drop = bool(baseline and a and "works" in a and len(old_by_key) > 1 and not a["works"])
            if not pid or not a or "unavailable" in a or bad_new or suspect_drop:
                ledger.extend(old_by_key.values())
                metrics[k]["paper_unverified_or_unavailable"] += 1
                if pid and a and ("unavailable" in a or bad_new or suspect_drop):
                    review.append(
                        dict(
                            school=k,
                            id=rid,
                            name=p["name"],
                            reason="dblp_pid_conflict_or_unavailable",
                            source="https://dblp.org/pid/" + pid + ".html",
                        )
                    )
                if baseline and any(int(y) < year - 4 or int(y) > year for y in baseline["annual"]):
                    baseline["annual"] = {y: v for y, v in baseline["annual"].items() if int(y) >= year - 4}
                    baseline["recent_papers"] = [w for w in baseline["recent_papers"] if w["year"] >= year - 4]
                continue
            works = a["works"]
            new_by_key = {w["dblp_key"]: w for w in works}
            metrics[k]["verified_paper_profiles"] += 1
            p["dblp"] = {
                **(baseline or {}),
                "pid": pid,
                "url": "https://dblp.org/pid/" + pid + ".html",
                "author_name": a["author_name"],
                "identity_evidence": baseline["identity_evidence"]
                if baseline
                else ["explicit_author_pid_on_named_homepage", "confirmed_in_current_dblp_dump"],
                "indexed_total": a["indexed_total"],
                "annual": {str(y): sum(w["year"] == y for w in works) for y in range(year - 4, year + 1)},
                "recent_papers": works[:10],
                "as_of": day,
                "snapshot_md5": source["md5"],
            }
            if not baseline:
                events.append(
                    dict(
                        type="paper_profile_linked",
                        school=k,
                        id=rid,
                        name=p["name"],
                        source=p["dblp"]["url"],
                        before=None,
                        after={
                            "pid": pid,
                            "author_name": a["author_name"],
                            "existing_catalogue_records": len(works),
                        },
                    )
                )
                p.pop("dblp_candidate_for_review", None)
            for key in sorted(new_by_key.keys() - old_by_key.keys()) if baseline else []:
                events.append(
                    dict(
                        type="paper_indexed",
                        school=k,
                        id=rid,
                        name=p["name"],
                        source=p["dblp"]["url"],
                        paper=new_by_key[key],
                    )
                )
            for key in sorted(old_by_key.keys() - new_by_key.keys()) if baseline else []:
                events.append(
                    dict(
                        type="paper_no_longer_indexed",
                        school=k,
                        id=rid,
                        name=p["name"],
                        source=p["dblp"]["url"],
                        paper=old_by_key[key],
                    )
                )
            for key in sorted(new_by_key.keys() & old_by_key.keys()):
                a1, b = old_by_key[key], new_by_key[key]
                if any(a1.get(f) != b.get(f) for f in ("year", "title", "venue", "url")):
                    events.append(
                        dict(
                            type="paper_metadata_changed",
                            school=k,
                            id=rid,
                            name=p["name"],
                            source=p["dblp"]["url"],
                            before={f: a1.get(f) for f in b},
                            after=b,
                        )
                    )
            ledger.extend(dict(faculty_id=rid, **w) for w in works)
            p["recent_topic_evidence"] = trends(works)
        work[k] = ledger
    return work, source, error
