"""Additional DBLP records corroborated by public identity and employment links.

Resolve after the provider lookups. A conflicting ORCID is never propagated
to the citation API. The current XML dump is the only source for works.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict

from .attribution import overlap, signatures
from .author_index import abbreviated, directory_index
from .citation_sources import orcid
from .crossref import matches_school
from .directories import CSR
from .evidence import names_for, normname
from .identity import compatible, link_key, raw_name, variants
from .scholar import profile_id


def register_aliases(p, refs):
    """No nickname dictionary. Both an identifier and a personal address must agree."""
    cert = p.get("refresh", {}).get("bibliographic_name") or {}
    names = {cert.get("name"), *cert.get("aliases", [])} - {None}
    url = link_key(cert.get("homepage"))
    if not url:
        return names
    for r in refs:
        if not r.get("name") or url != link_key(r.get("homepage")):
            continue
        if (cert.get("scholar") and cert["scholar"] == r.get("scholarid")) or (
            cert.get("orcid") and cert["orcid"] == orcid(r.get("orcid"))
        ):
            # A shared lab page cannot justify a different family name.
            family = re.sub(r" \d{4}$", "", r["name"]).split()[-1]
            if normname(family) == normname(p["name"].split()[-1]):
                names.add(r["name"])
    return names


def check(p, entry, aliases, known_codes, proofs):
    label = entry["name"]
    simple = re.sub(r" \d{4}$", "", label)
    register = any(raw_name(label) == raw_name(n) for n in aliases)
    if not register and not any(
        compatible(v, simple) for n in names_for(p) if n for v in variants(n)
    ):
        return
    rf = p.get("refresh") or {}
    if not (rf.get("official_directory_seen") and rf.get("current_role_reconfirmed")):
        return
    cert = rf.get("bibliographic_name") or {}
    observed = {link_key(u) for u in rf.get("named_profile_pages", [])} - {None}
    page = {link_key(u) for u in entry["urls"]} - {None}
    university = next(
        (v for v in entry["affiliations"] if matches_school(p["school_key"], v)), None
    )
    reference = link_key(cert.get("homepage"))
    scholar = {n for u in entry["urls"] if (n := profile_id(u))}
    codes = {n for u in entry["urls"] if (n := orcid(u))}
    sids = set(rf.get("scholar_profiles", {}))
    if cert.get("scholar"):
        sids.add(cert["scholar"])
    common_id = bool(codes & known_codes)
    common_home = bool(observed & page)
    common_scholar = bool(len(scholar) == 1 and scholar == sids)
    stated_home = bool(register and reference and reference in page)
    cross_code = bool(codes and known_codes and not codes & known_codes)
    cross_scholar = bool(scholar and sids and not scholar & sids)
    if cross_code or cross_scholar:
        # An independent identifier plus a university link is necessary
        # even for the limited expansion to individual publication records.
        if not (
            (common_id or common_scholar) and (common_home or university or stated_home)
        ):
            return
    elif not (
        common_home
        or common_id
        or common_scholar
        or stated_home
        or (register and university)
        or (university and proofs)
    ):
        return
    return dict(
        pid=entry["pid"],
        author_name=label,
        record="https://dblp.org/pid/" + entry["pid"] + ".html",
        institution=university,
        registry=CSR if register else None,
        site_agreement=common_home or stated_home,
        shared_orcid=common_id,
        shared_scholar=common_scholar,
        identifier_conflict=cross_code or cross_scholar,
    )


def expand(people, refs, works, ids, client, day, more):
    from .bibliography import bibliography

    path = client.path / "dblp"
    dump = path / "dblp.xml.gz"
    snapshot = path / "snapshot.json"
    if not snapshot.is_file() or not dump.is_file():
        return {"available": False}
    meta = json.loads(snapshot.read_bytes())
    if (
        not meta.get("md5")
        or meta.get("bytes") != dump.stat().st_size
        or meta["md5"] != getattr(client, "current_dblp_md5", None)
    ):
        return {"available": False}
    year = int(day[:4])
    stats = Counter()
    owners = {p["dblp"]["pid"] for p in people.values() if p.get("dblp")}
    targets = {
        i: p
        for i, p in people.items()
        if not p.get("dblp") and not p.get("dblp_candidate_for_review")
    }
    names = {}
    aliases = {}
    for i, p in targets.items():
        aliases[i] = register_aliases(p, refs.get(p["school_key"], []))
        ns = [*names_for(p), *aliases[i]]
        names[i] = {normname(n) for n in ns if n} | {abbreviated(n) for n in ns if n}
        names[i].discard(None)
    all_names = set().union(*names.values())
    idx = directory_index(
        dump, path / ("authors-v4-" + meta["md5"] + ".json.gz"), all_names
    )
    chosen = defaultdict(list)
    pending = defaultdict(set)
    support = {}
    for i, p in targets.items():
        checked = [
            w
            for provider in more
            for w in provider.get(i, [])
            if w.get("proof", {}).get("source")
            in ("homepage", "orcid", "semantic_scholar")
        ]
        support[i] = signatures(checked)
        codes = set(ids.get(i, {}).get("orcid", {}))
        candidates = {
            item["pid"]: item for key in names[i] for item in idx.get(key, [])
        }
        for pid, e in candidates.items():
            if pid in owners:
                continue
            finding = check(p, e, aliases[i], codes, support[i])
            if finding:
                chosen[i].append(finding)
                pending[pid].add(i)
    requests = {pid for pid, claimants in pending.items() if len(claimants) == 1}
    if not requests:
        return dict(candidates=0)
    try:
        verified, latest = bibliography(
            client.path, requests, year, current_snapshot=(dump, meta)
        )
        if latest.get("md5") != meta["md5"]:
            return dict(mismatched_snapshot=True)
    except (ValueError, OSError, EOFError, RuntimeError) as exc:
        return dict(unavailable=type(exc).__name__)
    for i, entries in chosen.items():
        p = targets[i]
        options = []
        for proof in entries:
            a = verified.get(proof["pid"]) or {}
            if not a.get("works") or a.get("author_name") != proof["author_name"]:
                continue
            from .publications import canonical_doi

            independent = {
                s
                for w in a["works"]
                if (s := overlap(support[i], dict(w, doi=canonical_doi(w.get("url")))))
            }
            proof["corroborated_titles"] = len(independent)
            if not (
                proof["site_agreement"]
                or proof["shared_orcid"]
                or proof["shared_scholar"]
                or proof["registry"]
                and proof["institution"]
                or len(independent) >= 2
            ):
                continue
            options.append((proof, a))
        if len(options) != 1:
            continue
        proof, a = options[0]
        # Conflicting IDs stay visible for review. They do not supply new totals.
        if proof["identifier_conflict"]:
            p.setdefault("citation_review", []).append(
                dict(reason="conflicting_registry_identifiers", record=proof["record"])
            )
            stats["identifier_conflicts"] += 1
        p["refresh"]["secondary_dblp_identity"] = proof
        p["dblp"] = dict(
            pid=proof["pid"],
            author_name=a["author_name"],
            identity_evidence=["current_dump", "secondary_identity_review"],
            url=proof["record"],
            as_of=day,
            snapshot_md5=meta["md5"],
            indexed_total=a["indexed_total"],
            recent_papers=a["works"][:10],
            annual={
                str(y): sum(w["year"] == y for w in a["works"])
                for y in range(year - 4, year + 1)
            },
        )
        works[p["school_key"]].extend(dict(w, faculty_id=i) for w in a["works"])
        stats["confirmed"] += 1
    return dict(stats, candidates=len(requests))
