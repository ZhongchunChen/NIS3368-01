"""Trace author totals to the individual's works. Do not add split-profile totals."""

from __future__ import annotations

from collections import Counter, defaultdict

from .citation_sources import (
    INSTITUTION_IDS,
    Source,
    chunks,
    institution_match,
    orcid,
    save,
)
from .editions import title_for_match
from .scholar import profile_id


def signatures(works):
    """Identifiers of nontrivial, independent titles, with DOIs as the first choice."""
    from .publications import canonical_doi

    result = {}
    for item in works:
        doi = canonical_doi(item.get("doi") or item.get("url"))
        title = title_for_match(item["title"])
        if doi:
            result[("doi", doi)] = title
        if len(title) >= 25:
            for y in range(item["year"] - 1, item["year"] + 2):
                result[("title", title, y)] = title
    return result


def overlap(keys, w):
    t = title_for_match(w["title"])
    if ("doi", w.get("doi")) in keys:
        return keys[("doi", w["doi"])]
    return keys.get(("title", t, w["year"]))


def recover_candidates(rows, oa, works, independent, client, ids, day):
    """Require two separate publications, a byline at the school, and a single owner."""
    known = defaultdict(list)
    for group in works.values():
        for w in group:
            known[w["faculty_id"]].append(w)
    for extra in independent:
        for i, group in extra.items():
            known[i].extend(
                w
                for w in group
                if w["proof"]["source"] in {"homepage", "crossref", "orcid"}
            )
    owners = defaultdict(set)
    anchored = defaultdict(dict)
    for rid, p in rows.items():
        m = p.get("citation_metrics", {}).get("openalex", {})
        if m.get("author_id"):
            owners[m["author_id"]].add(rid)
        if m.get("status") not in ("no_confirmed_author", "multiple_authors_for_orcid"):
            continue
        codes = set(ids[rid].get("orcid", {}))
        if len(codes) > 1 or len(known[rid]) < 2:
            continue
        index = signatures(known[rid])
        candidates = defaultdict(dict)
        local = set()
        for w in oa.get(rid, []):
            proof = w["proof"]
            uid = proof["author_id"]
            if not proof.get("candidate_only"):
                continue
            sig = overlap(index, w)
            if not sig:
                continue
            candidates[uid][sig] = w.get("doi") or proof["url"]
            if INSTITUTION_IDS.get(p["school_key"]) in w.get("_institutions", []):
                local.add(uid)
        # Even a single supported work on a second ID can indicate an
        # actual split. Do not choose a profile by number of citations.
        if len(candidates) != 1:
            continue
        uid = next(iter(candidates))
        matches = set(candidates[uid].values())
        if uid not in local or len(matches) < 2:
            continue
        owners[uid].add(rid)
        anchored[uid][rid] = sorted(matches)
    ready = [u for u in sorted(anchored) if len(owners[u]) == 1]
    api = Source("openalex", client)
    n = 0
    try:
        for batch in chunks(ready, 45):
            result = api.call(
                "authors",
                dict(
                    filter="openalex:" + "|".join(batch),
                    select="id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations",
                    per_page=100,
                ),
            )
            for item in (result or {}).get("results", []):
                uid = (item.get("id") or "").split("/")[-1]
                if uid not in batch:
                    continue
                rid = next(iter(anchored[uid]))
                p = rows[rid]
                code = orcid(item.get("orcid"))
                expected = ids[rid].get("orcid", {})
                if expected and code and code not in expected:
                    continue
                employer = institution_match(p, item, int(day[:4]))
                if not employer:
                    continue
                proof = dict(
                    method="two_named_papers",
                    work_ids=anchored[uid][rid][:5],
                    affiliation=employer,
                    resolution="independent_works_and_byline",
                )
                if save(p, api, item, proof):
                    n += 1
                    for w in oa.get(rid, []):
                        if w["proof"].get("author_id") == uid:
                            w["proof"].pop("candidate_only", None)
    finally:
        api.session.close()
    return dict(candidates=len(ready), resolved=n, calls=dict(api.calls), stop=api.stop)


def assess(rows, oa, dblp, extras, complete=True):
    """A matching author row is insufficient if a substantial independent bibliography contradicts it."""
    log = Counter()
    independent = defaultdict(list)
    for group in dblp.values():
        for w in group:
            independent[w["faculty_id"]].append(w)
    for provider in extras:
        for rid, items in provider.items():
            independent[rid].extend(
                w
                for w in items
                if w["proof"]["source"] in ("crossref", "homepage", "orcid")
            )
    gsowners = defaultdict(list)
    for rid, p in rows.items():
        gs = p.get("google_scholar") or {}
        if (uid := profile_id(gs.get("url"))) and gs.get("total_citations") is not None:
            gsowners[uid].append(rid)
    for members in gsowners.values():
        if len(members) < 2:
            continue
        for rid in members:
            p = rows[rid]
            gs = p["google_scholar"]
            p.setdefault("citation_review", []).append(
                dict(reason="shared_scholar_profile", candidate=dict(gs))
            )
            gs.update(
                total_citations=None,
                check=dict(gs["check"], status="shared_scholar_profile"),
            )
            gs.pop("measurement_source", None)
            gs.pop("measurement_evidence", None)
            log["shared_scholar_profile"] += 1
    for rid, p in rows.items():
        m = p.get("citation_metrics", {}).get("openalex", {})
        if m.get("status") != "verified":
            continue
        keys = signatures(independent[rid])
        denom = len(set(keys.values()))
        works = [
            w
            for w in oa.get(rid, [])
            if w["proof"].get("author_id") == m.get("author_id")
        ]
        matches = {sig for w in works if (sig := overlap(keys, w))}
        byline = sum(
            INSTITUTION_IDS.get(p["school_key"])
            in (w["proof"].get("institutions") or [])
            for w in works
        )
        proof = m.get("evidence") or {}
        reason = None
        disputed = (
            p.get("refresh", {})
            .get("secondary_dblp_identity", {})
            .get("identifier_conflict")
        )
        if disputed and len(matches) < 2:
            reason = "unresolved_registry_owner"
        elif complete and denom >= 5 and not matches and len(works) >= 4:
            reason = "disjoint_bibliographies"
        elif complete and denom >= 12 and len(works) <= 1 and not matches:
            reason = "likely_split_profile"
        elif (
            proof.get("method") == "name_and_affiliation"
            and not byline
            and not matches
            and not proof.get("corroborated_work_ids")
            and complete
        ):
            reason = "missing_work_support"
        if len(matches) >= 2:
            grade = "corroborated_works"
        elif len(matches) == 1:
            grade = "one_corroborated_work"
        elif byline:
            grade = "institutional_byline"
        else:
            grade = "author_record_only"
        proof["work_check"] = dict(
            qualified_works=len(works),
            independent_titles=denom,
            shared_titles=len(matches),
            institutional_bylines=byline,
            grade=grade,
            complete_scan=bool(complete),
        )
        m["evidence"] = proof
        if reason:
            p.setdefault("citation_review", []).append(dict(reason=reason, candidate=m))
            p["citation_metrics"]["openalex"] = dict(
                status=reason, total_citations=None
            )
            log[reason] += 1
        else:
            log[grade] += 1
            totals = [
                m["total_citations"],
                (p.get("google_scholar") or {}).get("total_citations"),
                p["citation_metrics"]
                .get("semantic_scholar", {})
                .get("total_citations"),
            ]
            totals = [n for n in totals if type(n) is int]
            if (
                len(totals) >= 2
                and max(totals) >= 500
                and max(totals) > 10 * max(1, min(totals))
                and not any(
                    r.get("reason") == "cross_source_difference"
                    for r in p.get("citation_review", [])
                )
            ):
                p.setdefault("citation_review", []).append(
                    dict(reason="cross_source_difference", observations=totals)
                )
    return dict(log)


def expanded_search(rows, ids, client, day):
    """Search the remaining names, requiring a full author and exact campus.

    Short batches may combine several schools for discovery. Always check
    the specific person's institution again. A truncated response may supply
    per-paper leads, but cannot establish an unambiguous citation profile.
    """
    import re

    from .citation_sources import author_values
    from .identity import variants
    from .net import clean

    names = defaultdict(set)
    for rid, p in rows.items():
        if (
            p.get("citation_metrics", {}).get("openalex", {}).get("status")
            != "no_confirmed_author"
        ):
            continue
        if p["school_key"] not in INSTITUTION_IDS or not p["refresh"].get(
            "official_directory_seen"
        ):
            continue
        if len(ids[rid].get("orcid", {})) > 1 or p["refresh"].get(
            "openalex_work_candidates"
        ):
            continue
        for variant in variants(p["name"]):
            raw = clean(re.sub("[^a-zA-ZÀ-ž' -]", " ", variant))
            if 2 <= len(raw.split()) <= 5 and len(raw) <= 66:
                names[p["school_key"], raw].add(rid)
    unique = defaultdict(dict)
    partial = set()
    owners = defaultdict(set)
    for rid, p in rows.items():
        m = p.get("citation_metrics", {}).get("openalex", {})
        if m.get("author_id"):
            owners[m["author_id"]].add(rid)
    api = Source("openalex", client)
    log = Counter()
    api.budget = 0.030
    try:
        for batch in chunks(sorted(names), 25):
            institutions = "|".join(sorted({INSTITUTION_IDS[k] for k, n in batch}))
            terms = "|".join(dict.fromkeys(n for k, n in batch))
            query = (
                "affiliations.institution.id:"
                + institutions
                + ",display_name.search:"
                + terms
            )
            res = api.call(
                "authors",
                dict(
                    filter=query,
                    select="id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations",
                    per_page=200,
                ),
            )
            if not res:
                continue
            vals = res.get("results", [])
            truncated = len(vals) < res.get("meta", {}).get("count", 0)
            if truncated:
                log["partial"] += 1
            for k, n in batch:
                for rid in names[k, n]:
                    p = rows[rid]
                    if truncated:
                        partial.add(rid)
                    for a in vals:
                        if not (v := author_values(p, "openalex", a)):
                            continue
                        proof = institution_match(p, a, int(day[:4]))
                        expected = ids[rid].get("orcid", {})
                        code = orcid(a.get("orcid"))
                        if expected and code and code not in expected:
                            continue
                        if not proof:
                            continue
                        uid = v["author_id"]
                        owners[uid].add(rid)
                        unique[rid][uid] = (a, proof, api.observed)
        for rid, hits in unique.items():
            p = rows[rid]
            if len(hits) == 1 and rid not in partial:
                uid = next(iter(hits))
                if owners[uid] == {rid}:
                    a, proof, api.observed = hits[uid]
                    proof["resolution"] = "expanded_name_search"
                    if save(p, api, a, proof):
                        log["resolved"] += 1
                        continue
            for uid in hits:
                if len(owners[uid]) == 1:
                    p["refresh"].setdefault("openalex_work_candidates", {})[uid] = (
                        "ambiguous_secondary_search"
                    )
    finally:
        api.session.close()
    return dict(log, calls=dict(api.calls), stop=api.stop)
