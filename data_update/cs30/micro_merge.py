"""Join subject-specific evidence without treating a group bibliography as its PI's."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from . import attribution, crossref, paper_recovery, publications, registry_works
from . import citation_sources as cs
from .evidence import names_for
from .identity import strict_byline
from .publications import norm_title


def roster(pp):
    return {i: p for g in pp.values() for i, p in g.items()}


def formal_byline(p, name):
    """A parenthesized nickname is a retrieval hint, never sole proof for a split ID."""
    if not name or not cs.name_matches(p, [name]) or not strict_byline(p, name):
        return False
    formal = [
        re.sub(r'\s*(?:\([^)]*\)|“[^”]+”|"[^"]+")\s*', " ", n).strip()
        for n in names_for(p)
        if n
    ]
    return any(
        cs.name_matches({"name": n}, [name]) for n in formal if len(n.split()) >= 2
    )


def additional(rows, ids, client, day, prelim, bib, home, labs, oa):
    picks = {i: p for i, p in rows.items() if prelim[i]["tier"] != "outside"}
    covered = {w["faculty_id"] for g in bib["works"].values() for w in g}
    covered.update(i for src in [home, labs] for i, works in src.items() if works)
    covered.update(
        i
        for i, g in oa.items()
        if any(
            cs.INSTITUTION_IDS[rows[i]["school_key"]] in w.get("_institutions", [])
            and not w["proof"].get("candidate_only")
            for w in g
        )
    )
    reg, reginfo = publications.registry_works(picks, ids, client, day)
    covered.update(i for i, ws in reg.items() if ws)
    which = {
        i: p for i, p in picks.items() if prelim[i]["tags"] or p.get("laboratory_links")
    }
    gap, stats = crossref.recover(which, ids, client, day, covered)
    return {
        "registry": reg,
        "crossref": gap,
        "report": {"orcid": reginfo, "crossref": stats},
    }


def doi_join(rows, home_refs, client, day, other, bib):
    known = {r["faculty_id"] for g in bib["works"].values() for r in g}
    known.update(i for src in other for i, ww in src.items() if ww)
    links = {
        i: {**p["refresh"].get("lab_doi_links", {}), **home_refs.get(i, {})}
        for i, p in rows.items()
    }
    found, report = paper_recovery.resolve_dois(rows, client, day, links, known)
    return {"works": found, "report": report}


def corroborate_candidates(rows, oa):
    """For split profiles, keep *individual* full bylines with campus and repeated coauthor.
    Never transfer an author citation total along a coauthor link.
    """
    owners = defaultdict(set)
    for i, items in oa.items():
        for w in items:
            owners[w["proof"]["author_id"]].add(i)
    log = Counter()
    for i, items in oa.items():
        p = rows[i]
        org = cs.INSTITUTION_IDS[p["school_key"]]
        by_uid = defaultdict(list)
        peers = defaultdict(lambda: defaultdict(set))
        for w in items:
            pr = w["proof"]
            if (
                not pr.get("candidate_only")
                or pr.get("competing_ids")
                or w.get("_extra_anchor")
            ):
                continue
            uid = pr["author_id"]
            name = pr.get("author")
            if owners[uid] != {i} or org not in w.get("_institutions", []):
                continue
            if not formal_byline(p, name):
                continue
            if len(w.get("_peers", [])) > 30:
                continue
            by_uid[uid].append(w)
            for co in set(w.get("_peers", [])):
                peers[uid][co].add(norm_title(w["title"]))
        for uid, group in by_uid.items():
            strong = {peer for peer, keys in peers[uid].items() if len(keys) >= 2}
            for w in group:
                if linked := strong.intersection(w.get("_peers", [])):
                    w["_extra_anchor"] = "named_campus_recurring_team"
                    w["proof"]["linked_coauthors"] = sorted(linked)[:4]
                    log["articles"] += 1
            if strong:
                log["author_ids"] += 1
    return dict(log)


def merge(st, bib, oa, ids, client, day, providers, complete, expanded=None):
    pp = st["people"]
    rows = roster(pp)
    db = bib["works"]
    details = {}
    details["more_dblp"] = (
        expanded
        if expanded is not None
        else registry_works.expand(rows, bib["refs"], db, ids, client, day, providers)
    )
    details["new_authors"] = attribution.recover_candidates(
        rows, oa, db, providers, client, ids, day
    )
    paper_recovery.verify_split_articles(rows, oa, db, client)
    details["split_byline"] = corroborate_candidates(rows, oa)
    details["screening"] = publications.screen_authorships(rows, oa, db, providers)
    details["ownership"] = attribution.assess(
        rows, oa, db, providers, complete=complete
    )
    works, details["merge"] = publications.unify(pp, db, [oa, *providers])
    return works, details
