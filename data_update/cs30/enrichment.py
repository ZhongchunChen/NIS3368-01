"""Refresh lab evidence and follow students through named academic sources."""

from __future__ import annotations

import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from itertools import zip_longest
from urllib.parse import urlsplit

from pypdf import PdfReader

from .alumni import (
    DEGREE_JOB,
    PROF_HEAD,
    declares_lab,
    experiences,
    group_by_identity,
    group_links,
    headings_match,
    key,
    leader_evidence,
    legacy,
    orcid_fallback,
    person_url,
    roster_entries,
    scoped_nav_links,
    text,
    tree,
    within_site,
)
from .group_stats import apply_stats, group_stats
from .net import clean, weburl
from .scholar import ScholarReader, profile_id
from .scholar import update as update_scholar


def first_party_link(base, url):
    host = urlsplit(url).hostname or ""
    path = urlsplit(url).path.strip("/")
    if (
        re.fullmatch(r"(?:people|faculty|staff|alumni|directory|students|academics)(?:/people)?", path, re.I)
        and host.endswith(".edu")
        and (host.startswith(("cs.", "www.cs.", "www.", "engineering.", "eecs.")) or host.count(".") == 1)
    ):
        return False
    return True


def cv_history(body, name, url):
    try:
        pdf = PdfReader(BytesIO(body))
        lines = [clean(x) for page in list(pdf.pages)[:4] for x in (page.extract_text() or "").splitlines()]
    except Exception:
        return None
    if not any(key(s) == key(name) for s in lines[:12]):
        return None
    result = []
    section = None
    for line in lines:
        m = PROF_HEAD.fullmatch(line)
        if m:
            section = "education" if "education" in line.lower() else "experience"
            continue
        if re.match(
            r"^(?:publications|research interests|selected papers|awards|references|professional service|students|teaching)\b",
            line,
            re.I,
        ):
            section = None
        if section and 12 < len(line) <= 360 and DEGREE_JOB.search(line) and "@" not in line:
            result.append(dict(kind=section, quote=line, source=url))
    return result


def student_history(p, rec, links, directory, client, day):
    attempts = {}
    experience = []
    seen = set()
    profile = None

    def save(entries):
        for item in entries:
            marker = (item["quote"], item["source"])
            if marker not in seen:
                seen.add(marker)
                experience.append(item)

    for u, direct in [(v, True) for v in sorted(links)] + [
        (v, False) for v in directory.get(key(rec["name"]), []) if v not in links
    ]:
        reply = client.get(u)
        attempts[u] = reply.error or "read"
        if not reply.ok:
            continue
        if reply.body.startswith(b"%PDF"):
            details = cv_history(reply.body, rec["name"], reply.url) if direct else None
            if details is not None:
                profile = reply.url
                save(details)
            continue
        doc = tree(reply.body)
        if doc is None:
            continue
        if not direct:
            quoted = text(doc)
            if not re.search(
                r"(?:advised|supervised|advisor|adviser|supervisor).{0,60}" + re.escape(p["name"]), quoted, re.I
            ):
                attempts[u] = "advisor_not_corroborated"
                continue
        name = next((n for n in [rec["name"], *rec.get("aliases", [])] if headings_match(doc, n)), rec["name"])
        details = experiences(doc, name, reply.url)
        if details is None:
            attempts[u] = "student_identity_unconfirmed"
            continue
        profile = reply.url
        save(details)
        for a in doc.xpath("//a[@href]"):
            if not re.fullmatch(
                r"(?:my )?(?:CV|curriculum vitae|résumé|resume|biography|about me)", text(a), re.I
            ):
                continue
            cv = weburl(reply.url, a.get("href"))
            if not cv or cv in attempts or urlsplit(cv).hostname != urlsplit(reply.url).hostname:
                continue
            res = client.get(cv)
            attempts[cv] = res.error or "read"
            if res.ok:
                if res.body.startswith(b"%PDF"):
                    additional = cv_history(res.body, name, res.url)
                else:
                    cv_doc = tree(res.body)
                    additional = experiences(cv_doc, name, res.url) if cv_doc is not None else None
                if additional is not None:
                    save(additional)
                else:
                    attempts[cv] = "student_identity_unconfirmed"
            break
        if experience:
            break
    if profile and experience:
        return dict(
            profile=profile,
            status="verified_profile" if experience else "profile_without_parsed_experience",
            experiences=experience,
            attempts=attempts,
            checked_at=day,
        )
    lookup = orcid_fallback(p, rec, client, day)
    if profile and not lookup.get("experiences"):
        lookup = {
            **lookup,
            "lookup_status": lookup["status"],
            "status": "profile_without_parsed_experience",
            "profile": profile,
        }
    return dict(lookup, attempts=attempts, checked_at=day)


def enrich_one(p, directory, client, reader, day):
    group = p["group"]
    prior = {key(a["name"]): a for a in group.get("alumni_profiles", [])}
    initial = legacy(group)
    rosters = defaultdict(list)
    for record in initial:
        rosters[record["roster_source"]].append(record)
    sources = {u: "faculty_profile" for u in p["refresh"]["named_profile_pages"]}
    sources.update({u: "prior_roster" for u in rosters})
    for x in group["members_listed"]:
        sources.setdefault(x["source"], "prior_roster")
    for k in ("lab", "members", "alumni", "demographics"):
        if group["links"].get(k):
            sources[group["links"][k]] = "linked_lab"
    queue = [(u, typ, 0, None) for u, typ in sources.items()]
    attempts = {}
    scholar_ids = {}
    found = list(initial)
    statistics = []
    events = []
    while queue:
        u, kind, depth, affiliation = queue.pop(0)
        u = weburl(u)
        if not u or u in attempts:
            continue
        reply = client.get(u)
        attempts[u] = dict(scope=kind, status=reply.error or "read", source=reply.url)
        if not reply.ok:
            continue
        doc = tree(reply.body)
        if doc is None:
            attempts[u]["status"] = "unsupported_format"
            continue
        if kind == "faculty_profile":
            # Only follow identity-bearing links from a professor's named page.
            if not any(headings_match(doc, n) for n in [p["name"], *p["also_listed_as"]]) and not rosters.get(u):
                attempts[u]["status"] = "no_exact_heading_for_group_lookup"
                continue
            for a in doc.xpath("//a[@href]"):
                uid = profile_id(weburl(reply.url, a.get("href")))
                if uid and re.search(r"scholar", text(a) + " " + str(a.get("title", "")), re.I):
                    scholar_ids[uid] = reply.url
        scoped = kind != "linked_group_page"
        if not scoped:
            claim = leader_evidence(doc, [p["name"], *p["also_listed_as"]])
            if claim:
                affiliation = {"source": reply.url, "quote": claim}
            scoped = bool(affiliation)
        if scoped:
            if affiliation:
                attempts[u]["affiliation_evidence"] = affiliation
            found.extend(roster_entries(doc, reply.url, rosters.get(u, []), individual=kind == "faculty_profile"))
            statistics.extend(group_stats(doc, reply.url, day))
        else:
            attempts[u]["status"] = "group_relationship_unconfirmed"
        if depth < 2:
            targets = group_links(doc, reply.url)
            targets.update(scoped_nav_links(reply.body, reply.url))
            for link, label in targets.items():
                if link not in attempts and first_party_link(reply.url, link):
                    if depth == 1 and not re.search(
                        r"alumni|people|students|members|demograph|annual report", label, re.I
                    ):
                        continue
                    basis = affiliation
                    if scoped and within_site(reply.url, link):
                        basis = basis or {"source": reply.url, "quote": label}
                    else:
                        claim = declares_lab(doc, reply.url, link) if kind == "faculty_profile" else None
                        basis = {"source": reply.url, "quote": claim} if claim else None
                    if depth == 0 or scoped or within_site(reply.url, link):
                        queue.append((link, "linked_group_page", depth + 1, basis))
    update_scholar(p, scholar_ids, reader, day, events)
    # Keep distinct published evidence per person, including group membership vs advisor relationship.
    grouped = group_by_identity(found)
    seen_names = set()
    profiles = []
    for name_key, recs in sorted(grouped.items()):
        rec = max(
            recs,
            key=lambda x: (
                bool(x.get("degree")),
                bool(re.search("→|->|employment|postdoc|professor|now at|joined", x["roster_quote"], re.I)),
                len(x["roster_quote"]),
            ),
        )
        aliases = list(dict.fromkeys(v["name"] for v in recs))
        seen_names.update(key(n) for n in aliases)
        rec = {**rec, "aliases": aliases}
        links = {v["linked_profile"] for v in recs if v.get("linked_profile")}
        previous = next((prior[key(n)] for n in aliases if key(n) in prior), {})
        if previous.get("profile") and not previous["profile"].startswith("https://orcid.org/"):
            links.add(previous["profile"])
        res = student_history(p, rec, links, directory, client, day)
        items = list(
            dict.fromkeys(
                (v["roster_source"], v["roster_quote"], v["relationship"], v.get("section")) for v in [rec, *recs]
            )
        )
        row = dict(
            name=rec["name"],
            degree=rec["degree"],
            also_listed_as=[n for n in aliases if n != rec["name"]],
            roster_evidence=[
                dict(source=u, quote=q, relationship=r, section=section) for u, q, r, section in items
            ],
            **res,
        )
        outcomes = [
            item
            for item in row["roster_evidence"]
            if re.search(
                r"→|->|\b(?:first (?:position|job|placement)|now (?:at|with|a|an)|joined|went (?:on )?to|currently (?:at|with|a|an))\b",
                item["quote"],
                re.I,
            )
        ]
        row["reported_outcomes"] = outcomes
        if res.get("experiences"):
            row["evidence_observed_at"] = day
            for item in row["experiences"]:
                item["observed_at"] = day
            fresh = {(item["source"], item["quote"]) for item in row["experiences"]}
            for item in previous.get("experiences", []):
                if (item["source"], item["quote"]) not in fresh:
                    row["experiences"].append(
                        {
                            **item,
                            "observed_at": item.get("observed_at") or previous.get("evidence_observed_at"),
                            "retained_history": True,
                        }
                    )
        elif previous.get("experiences"):
            for k in ("experiences", "profile", "evidence_observed_at"):
                if k in previous:
                    row[k] = previous[k]
            row["retained_history"] = True
        profiles.append(row)
    for n, r in prior.items():
        if n not in seen_names:
            profiles.append({**r, "status": "roster_not_reconfirmed", "checked_at": day})
    old_sig = {(n, key(e["quote"]), e["source"]) for n, r in prior.items() for e in r.get("experiences", [])}
    new_sig = {(key(r["name"]), key(e["quote"]), e["source"]) for r in profiles for e in r.get("experiences", [])}
    if new_sig != old_sig:
        changed = next((r for r in profiles if r.get("experiences")), None)
        if changed:
            events.append(
                dict(
                    type="alumni_history_updated",
                    school=p["school_key"],
                    id=p["id"],
                    name=p["name"],
                    source=changed["experiences"][0]["source"],
                    before=len(old_sig),
                    after=len(new_sig),
                )
            )
    group["alumni_profiles"] = profiles
    before = [
        (x["metric"], x["year"], x["count"], x["total"], x["source"])
        for x in group.get("demographic_observations", [])
    ]
    apply_stats(group, statistics, day)
    after = [
        (x["metric"], x["year"], x["count"], x["total"], x["source"]) for x in group["demographic_observations"]
    ]
    if before != after and after:
        events.append(
            dict(
                type="group_statistics_changed",
                school=p["school_key"],
                id=p["id"],
                name=p["name"],
                source=after[0][-1],
                before=before,
                after=after,
            )
        )
    statuses = {a.get("status") for a in attempts.values()}
    group["evidence_check"] = {
        "checked_at": day,
        "sources": attempts,
        "alumni_status": "identified"
        if profiles
        else "no_identifiable_roster_in_pages_read"
        if "read" in statuses
        else "no_readable_scoped_source",
        "demographics_status": "published_aggregate"
        if statistics
        else "no_verified_aggregate_in_pages_checked"
        if "read" in statuses
        else "no_readable_scoped_source",
    }
    return events


def enrich(people, client, day, workers):
    directory = defaultdict(set)
    school_records = [records.values() for records in people.values()]
    all_records = [person for group in zip_longest(*school_records) for person in group if person is not None]
    for p in all_records:
        for n in [p["name"], *p["also_listed_as"]]:
            for u in (p.get("official_profile"), p.get("personal_homepage")):
                if person_url(u):
                    directory[key(n)].add(u)
    reader = ScholarReader(client)
    events = []
    with ThreadPoolExecutor(workers) as pool:
        for i, changes in enumerate(
            pool.map(lambda p: enrich_one(p, directory, client, reader, day), all_records), 1
        ):
            events.extend(changes)
            if i % 500 == 0:
                print("Checked research groups and citation profiles", i, "/", len(all_records), flush=True)
    return events
