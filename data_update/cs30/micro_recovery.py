"""Resolve publications for engineering faculty with limited coverage in CS indices."""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter, defaultdict

from . import citation_sources as cs
from . import publications as pubs
from .evidence import names_for
from .identity import signature, strict_byline, variants
from .net import clean


def forms(p):
    for name in names_for(p):
        for v in variants(name):
            n = clean(re.sub(r"[^\w '-]", " ", v))
            words = n.split()
            if len(words) < 2 or len(n) > 60:
                continue
            yield n
            if len(words) >= 3 and len(words[0]) > 1:
                yield words[0] + " " + words[-1]
            if "-" in n:
                yield n.replace("-", " ")


def local_hits(rows, api):
    """Inspect each already downloaded author's OWN affiliation in this run's work batches."""
    names = defaultdict(set)
    found = defaultdict(lambda: defaultdict(dict))
    for rid, p in rows.items():
        for n in forms(p):
            parts = signature(n)
            if len(parts) > 1 and len(parts[0]) > 1:
                names[cs.INSTITUTION_IDS[p["school_key"]], parts[0], parts[-1]].add(rid)
    for path in sorted(api.directory.glob("*.json.gz")):
        try:
            raw = json.loads(gzip.decompress(path.read_bytes()))["data"]
        except (OSError, ValueError, KeyError):
            continue
        if not isinstance(raw, dict):
            continue
        for item in raw.get("results", []):
            if not item.get("authorships") or item.get("is_retracted"):
                continue
            for a in item["authorships"]:
                au = a.get("author") or {}
                uid = (au.get("id") or "").split("/")[-1]
                if not re.fullmatch("A[0-9]+", uid):
                    continue
                n = au.get("display_name") or ""
                parts = signature(n)
                if len(parts) < 2:
                    continue
                rawname = a.get("raw_author_name") or n
                for org in a.get("institutions") or []:
                    inst = (org.get("id") or "").split("/")[-1]
                    for rid in names.get((inst, parts[0], parts[-1]), ()):
                        p = rows[rid]
                        if not strict_byline(p, rawname) or not cs.name_matches(
                            p, [n, rawname]
                        ):
                            continue
                        if not cs.name_matches(p, [rawname]):
                            continue
                        key = pubs.norm_title(item.get("title") or "")
                        if len(key) >= 22:
                            found[rid][uid][key] = item["id"]
    return found


def augment(people, oa, ids, client, day):
    """Only unique name + institution candidates with direct work evidence may supply totals."""
    from .micro_merge import formal_byline

    rows = {i: p for g in people.values() for i, p in g.items()}
    owners = defaultdict(set)
    remaining = {}
    for i, p in rows.items():
        metric = p.get("citation_metrics", {}).get("openalex", {})
        if metric.get("author_id"):
            owners[metric["author_id"]].add(i)
        for uid in p["refresh"].get("openalex_work_candidates", {}):
            owners[uid].add(i)
        if (
            metric.get("status") == "no_confirmed_author"
            and len(ids[i].get("orcid", {})) <= 1
        ):
            remaining[i] = p
    if not remaining:
        return oa, {"eligible": 0}
    api = cs.Source("openalex", client)
    api.budget = 0.155
    witnesses = local_hits(remaining, api)
    by_school = defaultdict(lambda: defaultdict(set))
    found = defaultdict(dict)
    partial = set()
    stats = Counter()
    uidmap = defaultdict(set)
    for i, p in remaining.items():
        for uid in set(witnesses[i]) | set(
            p["refresh"].get("openalex_work_candidates", {})
        ):
            uidmap[uid].add(i)
        if not uidmap or not p["refresh"].get("openalex_work_candidates"):
            for n in forms(p):
                by_school[p["school_key"]][n].add(i)

    def check(i, a):
        p = remaining[i]
        if not (author := cs.author_values(p, "openalex", a)):
            return
        uid = author["author_id"]
        codes = ids[i].get("orcid", {})
        if codes and cs.orcid(a.get("orcid")) and cs.orcid(a["orcid"]) not in codes:
            return
        proof = cs.institution_match(p, a, int(day[:4]))
        if not proof:
            return
        owners[uid].add(i)
        found[i][uid] = (a, proof, api.observed)

    def query(f):
        return (
            api.call(
                "authors",
                {
                    "filter": f,
                    "per_page": 200,
                    "select": "id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations",
                },
            )
            or {}
        )

    try:
        for batch in cs.chunks(sorted(uidmap), 55):
            for a in query("openalex:" + "|".join(batch)).get("results", []):
                for i in uidmap[a["id"].split("/")[-1]]:
                    check(i, a)
        for k, ns in sorted(by_school.items()):
            for group in cs.chunks(sorted(ns), 12):
                batch = {i for n in group for i in ns[n]}
                res = query(
                    "affiliations.institution.id:"
                    + cs.INSTITUTION_IDS[k]
                    + ",display_name.search:"
                    + "|".join(group)
                )
                values = res.get("results", [])
                if res.get("meta", {}).get("count", 0) > len(values):
                    partial.update(batch)
                for a in values:
                    for i in batch:
                        check(i, a)
    finally:
        api.session.close()
    todo = {}
    for i, items in found.items():
        p = rows[i]
        proposals = p["refresh"].setdefault("openalex_work_candidates", {})
        for uid in items:
            if owners[uid] == {i}:
                proposals.setdefault(uid, "campus_name_and_authorship")
        if 0 < len(proposals) <= 5:
            todo[i] = p
    stats.update(
        discovered=len(found),
        partial=len(partial),
        coauthor_leads=sum(bool(g) for g in witnesses.values()),
    )
    # The journal contains the earlier batches too. Recheck attribution across
    # the full roster so no campus can silently take an ID from another.
    more = {}
    if todo:
        combined, more = pubs.openalex_works(rows, client, day)
        for i in todo:
            if combined.get(i):
                oa[i] = combined[i]
    for i, p in remaining.items():
        candidates = found[i]
        options = (
            set(p["refresh"].get("openalex_work_candidates", {}))
            | set(candidates)
            | set(witnesses[i])
        )
        if len(options) != 1 or len(candidates) != 1 or i in partial:
            continue
        uid = next(iter(candidates))
        if owners[uid] != {i}:
            continue
        a, proof, observed = candidates[uid]
        valid = {}
        for w in oa.get(i, []):
            ref = w["proof"]
            if ref["author_id"] != uid or cs.INSTITUTION_IDS[
                p["school_key"]
            ] not in w.get("_institutions", []):
                continue
            if not formal_byline(p, ref.get("author")):
                continue
            key = pubs.norm_title(w["title"])
            if len(key) >= 22:
                valid[key] = ref["url"]
        if len(valid) < 2:
            continue
        api.observed = observed
        proof.update(
            resolution="campus_author_with_multiple_named_works",
            corroborated_work_ids=sorted(set(valid.values()))[:5],
        )
        if not cs.save(p, api, a, proof):
            continue
        for w in oa.get(i, []):
            if w["proof"]["author_id"] == uid:
                w["proof"].pop("candidate_only", None)
        stats["verified_before_screen"] += 1
    return oa, dict(
        stats,
        eligible=len(remaining),
        calls=dict(api.calls),
        stop=api.stop,
        work_batches=more,
    )


def backup_indices(pp, bib, rosters, client, day):
    from . import scholar

    rows = {i: p for g in pp.values() for i, p in g.items()}
    reader = scholar.ScholarReader(client)
    for p in rows.values():
        scholar.update(
            p,
            p["refresh"].get("scholar_profiles", {}),
            reader,
            day,
            [],
            reference=p["refresh"].get("scholar_reference"),
        )
    checks = Counter(
        (p["google_scholar"].get("check") or {}).get("status") for p in rows.values()
    )
    stats = cs.refresh(
        pp,
        bib["refs"],
        rosters,
        client,
        day,
        providers=("semantic_scholar",),
        works=bib["works"],
    )
    papers, log = pubs.semantic_works(rows, client, day)
    return papers, {"scholar": dict(checks), "semantic": stats, "papers": log}


def fill_tail(people, works, decisions, client, day, ids):
    """Follow externally deposited DOIs back to authors, keeping splits unresolved."""

    from . import crossref
    from .micro_export import SELECT, readings
    from .micro_merge import formal_byline
    from .publications import canonical_doi

    rows = {i: p for g in people.values() for i, p in g.items()}
    existing = defaultdict(list)
    for group in works.values():
        for w in group:
            existing[w["faculty_id"]].append(w)
    targets = {i: p for i, p in rows.items() if decisions[i]["tier"] in SELECT}
    articles = defaultdict(list)
    log = Counter()
    # Search deeper only for remaining empty profiles. Never repeat a rate-limited request.
    paused = bool(
        client.db.execute(
            "select 1 from pages where run=? and key like 'https://api.crossref.org/works?%' and code in (403,429) limit 1",
            (client.run,),
        ).fetchone()
    )
    for i, p in targets.items():
        if existing[i] or paused:
            continue
        if len(ids[i].get("orcid", {})) > 1:
            continue
        u = crossref.endpoint(p, day).replace("rows=30&", "rows=100&")
        r = client.get(u)
        log["http_" + str(r.status)] += 1
        if r.status in (429, 403):
            paused = True
        if not r.ok:
            continue
        try:
            items = json.loads(r.body)["message"]["items"]
        except (KeyError, ValueError, TypeError):
            continue
        for raw in items:
            try:
                w = crossref.work(p, raw, day, set(ids[i].get("orcid", {})))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            if w and formal_byline(p, w["proof"]["author"]):
                articles[i].append(w)
    print("Crossref second search", dict(log), len(articles), flush=True)
    bydoi = defaultdict(set)
    taken = defaultdict(set)
    for i, p in rows.items():
        m = p.get("citation_metrics", {}).get("openalex", {})
        if uid := m.get("author_id"):
            taken[uid].add(i)
        for v in p.get("citation_review", []):
            if uid := (v.get("candidate") or {}).get("author_id"):
                taken[uid].add(i)
    for i, p in targets.items():
        if (
            readings(p)
            or p.get("citation_metrics", {}).get("openalex", {}).get("status")
            != "no_confirmed_author"
        ):
            continue
        if len(ids[i].get("orcid", {})) > 1:
            continue
        found = set()
        for w in [*existing[i], *articles.get(i, [])]:
            proof = w.get("evidence") or [w.get("proof", {})]
            if not any(
                t.get("source") in ("crossref", "homepage", "orcid", "dblp")
                for t in proof
            ):
                continue
            doi = canonical_doi(w.get("doi") or w.get("url"))
            if doi and not re.search(r"[,|&\s]", doi):
                found.add(doi)
        if len(found) >= 2:
            for doi in sorted(found)[:30]:
                bydoi[doi].add(i)
    by_author = defaultdict(lambda: defaultdict(set))
    evidence = defaultdict(set)
    api = cs.Source("openalex", client)
    api.budget = 0.035
    try:
        for batch in cs.chunks(sorted(bydoi), 28):
            data = (
                api.call(
                    "works",
                    {
                        "filter": "doi:" + "|".join(batch),
                        "select": "id,title,publication_year,doi,authorships,is_retracted",
                        "per_page": 100,
                    },
                )
                or {}
            )
            for w in data.get("results", []):
                doi = canonical_doi(w.get("doi"))
                if w.get("is_retracted") or doi not in bydoi:
                    continue
                for i in bydoi[doi]:
                    p = targets[i]
                    matches = []
                    for a in w.get("authorships", []):
                        au = a.get("author") or {}
                        if not formal_byline(
                            p, a.get("raw_author_name") or au.get("display_name")
                        ):
                            continue
                        uid = (au.get("id") or "").split("/")[-1]
                        if not re.fullmatch(r"A\d+", uid):
                            continue
                        matches.append(
                            (
                                uid,
                                any(
                                    (inst.get("id") or "").endswith(
                                        "/" + cs.INSTITUTION_IDS[p["school_key"]]
                                    )
                                    for inst in a.get("institutions", [])
                                ),
                            )
                        )
                    if len(matches) == 1:
                        uid, local = matches[0]
                        by_author[i][uid].add(doi)
                        taken[uid].add(i)
                        if local:
                            evidence[i, uid].add(doi)
        eligible = {}
        for i, hits in by_author.items():
            if len(hits) != 1:
                continue
            uid = next(iter(hits))
            if taken[uid] == {i} and len(hits[uid]) >= 3 and len(evidence[i, uid]) >= 2:
                eligible[uid] = i
        for batch in cs.chunks(sorted(eligible), 36):
            data = (
                api.call(
                    "authors",
                    {
                        "filter": "openalex:" + "|".join(batch),
                        "select": "id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations",
                        "per_page": 100,
                    },
                )
                or {}
            )
            for author in data.get("results", []):
                uid = author["id"].split("/")[-1]
                if uid not in eligible:
                    continue
                i = eligible[uid]
                p = rows[i]
                campus = cs.institution_match(p, author, int(day[:4]))
                codes = ids[i].get("orcid", {})
                if not campus or (codes and cs.orcid(author.get("orcid")) not in codes):
                    continue
                proof = {
                    "method": "independent_dois_and_byline",
                    "affiliation": campus,
                    "matched_dois": sorted(by_author[i][uid]),
                    "institutional_dois": sorted(evidence[i, uid]),
                }
                if cs.save(p, api, author, proof):
                    log["resolved"] += 1
    finally:
        api.session.close()
    return articles, dict(
        log,
        profiles=len(articles),
        works=sum(map(len, articles.values())),
        dois=len(bydoi),
        calls=dict(api.calls),
        stop=api.stop,
    )
