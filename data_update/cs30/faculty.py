from __future__ import annotations

import copy
import hashlib
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

from .directories import CSR
from .evidence import (
    inactive,
    inspect_page,
    level,
    names_for,
    normname,
    own_domain,
    parse_notices,
    role,
)
from .net import Client, clean, usable_photo, weburl
from .profile_fields import invalid_topic, research, same_name
from .scholar import valid_profile_id
from .watch import urls_for


def uid(k, n):
    return k + "-" + hashlib.sha256((k + "|" + n).encode()).hexdigest()[:12]


def urlkey(u):
    return re.sub(r"^https?://(?:www\.)?", "", u or "").rstrip("/").casefold()


def weak(n):
    ws = re.findall(r"[\w-]+", re.sub(r"\s*\[Tech\]$|\s+\d{4}$", "", n))
    return normname(ws[0] + " " + ws[-1]) if len(ws) > 1 else normname(n)


def blank(k, school, n, date):
    return dict(
        id=uid(k, n),
        name=n,
        school_key=k,
        school=school["name"],
        as_of=date,
        also_listed_as=[],
        title=None,
        roster_categories=[],
        role_group="professorial_or_core",
        roster_sources=[],
        roster_snapshot=None,
        scope_basis="official_directory_or_program",
        supplement_affiliation_evidence=None,
        official_profile=None,
        personal_homepage=None,
        person_pages_read=[],
        portrait=None,
        official_topics=[],
        research_statements=[],
        curated_research=None,
        recent_topic_evidence=[],
        dblp=None,
        csrankings=None,
        google_scholar=dict(url=None, identity_source=None, total_citations=None, observed_at=None),
        group=dict(
            links={},
            members_listed=[],
            member_scope=None,
            alumni_outcomes=[],
            group_publication_counts=None,
            asian_student_share=None,
            asian_student_authorship_share=None,
            demographics_source=None,
        ),
        admissions=dict(
            verified_notices=[],
            historical_cohorts={},
            summer_or_visiting=None,
            visitor_evidence_for_review=[],
            dated_evidence_for_review=[],
            contact=None,
            program_routes_file="programs.json",
        ),
        community_notes=[],
        page_checks=[],
    )


def directory_plan(k, school, people, cards, csr, state, date):
    decisions = state["decisions"]
    seen = state["seen"]
    byname = defaultdict(set)
    byurl = defaultdict(set)
    loose = defaultdict(set)

    def add_index(rid, names, urls):
        for name in filter(None, names):
            byname[normname(name)].add(rid)
            loose[weak(name)].add(rid)
        for url in filter(None, urls):
            byurl[urlkey(url)].add(rid)

    for rid, d in decisions.items():
        add_index(rid, [d["name"], *d.get("names", [])], [d.get("profile")])
    for rid, p in people.items():
        cs = p.get("csrankings") or {}
        add_index(
            rid,
            names_for(p) + [cs.get("listed_name")],
            [p.get("official_profile"), p.get("personal_homepage")],
        )
    grouped = defaultdict(list)
    review = []
    candidates = {}
    if k == "cmu":
        # The bulletin sometimes has both a family-name-first and a given-name-first
        # listing. Require identical unit, doctorate and hiring year PLUS one
        # corroborating name in the current school-specific author register.
        registered = {normname(r.get("name")) for r in csr}
        catalog = {r["name"]: r for r in cards if r.get("catalog_line")}
        for name, row in catalog.items():
            reverse = " ".join(name.split()[::-1])
            if (
                len(name.split()) != 2
                or name == reverse
                or reverse not in catalog
                or normname(name) in registered
                or normname(reverse) not in registered
            ):
                continue

            def register_facts(r):
                line = r["catalog_line"]
                unit, _, education = line.partition("–")
                dept = unit.split(",", 2)[-1]
                if not education or not re.search(r"\b(?:19|20)\d{2}", education) or unit.count(",") < 2:
                    return None
                return re.sub(r"[^a-z0-9]", "", (dept + education).lower())

            if register_facts(row) and register_facts(row) == register_facts(catalog[reverse]):
                cards.remove(row)
                review.append(
                    {
                        "name": name,
                        "reason": "reversed_catalog_duplicate",
                        "same_as": reverse,
                        "source": row["roster"],
                    }
                )
    for ent in csr:
        cards.append(
            dict(
                name=re.sub(r" \d{4}$", "", ent["name"]),
                title="",
                profile=ent.get("homepage"),
                home=ent.get("homepage"),
                roster=CSR,
                section="CSRankings",
                topics=[],
                portrait=None,
                csr=ent,
            )
        )
    for c in cards:
        n = clean(c.get("name"))
        namekey = normname(n)
        t = clean(c.get("title"))
        source = c["roster"]
        supp = source == CSR
        if not 2 <= len(n.split()) <= 10 or len(n) > 88 or not namekey:
            continue
        exact = byname.get(namekey, set())
        pu = byurl.get(urlkey(c.get("profile")), set())
        overlap = exact & pu
        hit = overlap or exact or (pu & loose.get(weak(n), set()))
        if not hit and len(pu) == 1:
            same = next(iter(pu))
            known = people.get(same) or decisions.get(same, {})
            if known.get("name") and normname(known["name"].split()[-1]) == normname(n.split()[-1]):
                hit = {same}
        if len(hit) > 1:
            # The prior release explicitly merged these same-school duplicate records.
            active = hit & people.keys()
            if len(active) == 1 and all(
                decisions.get(r, {}).get("result") == "duplicate" for r in hit - active
            ):
                hit = active
        if len(hit) > 1:
            review.append({"name": n, "source": source, "reason": "identity_collision"})
            continue
        rid = next(iter(hit), None)
        previous = decisions.get(rid, {}) if rid else {}
        status = previous.get("result")
        prior_titles = seen.get(namekey, [])
        if rid not in people:
            if status in ("retired", "deceased", "departed", "external", "duplicate"):
                if t and level(t) and t not in prior_titles and not inactive(t, c.get("section") or ""):
                    review.append(dict(name=n, source=source, reason="conflict_with_prior_" + status))
                continue
            if status in ("future", "unconfirmed", "other_role") and (
                supp or (t in prior_titles and c.get("parser") != "midas_html")
            ):
                # Revisit previously incoming professors each cycle using their own page and an effective date.
                if status != "future" or supp:
                    continue
            if inactive(t, c.get("section") or "") or (
                len(t) > 1
                and not level(t)
                and not re.search("faculty|chair|director|dean", t, re.I)
                and not c.get("home")
            ):
                continue
            if not rid and namekey in seen and t in prior_titles:
                continue
            similar = loose.get(weak(n), set()) & people.keys()
            if not rid and similar:
                review.append(dict(name=n, source=source, reason="possible_name_variant"))
                continue
            rid = rid or uid(k, n)
            if rid not in candidates:
                p = blank(k, school, n, date)
                p["id"] = rid
                candidates[rid] = p
                add_index(rid, [n], [c.get("profile"), c.get("home")])
        if rid:
            grouped[rid].append(c)
    return grouped, candidates, review


def resolve_new_aliases(jobs, outcomes):
    """Collapse only pairs of new, same-school records with independent matching evidence."""
    groups = defaultdict(list)
    for i, (p, *_) in enumerate(outcomes):
        if p:
            groups[p["school_key"], weak(p["name"])].append(i)
    for indexes in groups.values():
        if len(indexes) != 2:
            continue
        i, j = indexes
        a, b = outcomes[i][0], outcomes[j][0]
        if not same_name(a["name"], b["name"]):
            continue
        links = [set(p["refresh"]["scholar_profiles"]) for p in (a, b)]
        refs = {ref["id"] for p in (a, b) if (ref := p["refresh"].get("scholar_reference"))}
        keys = [{r["_contact"] for r in jobs[n][1] if r.get("_contact")} for n in (i, j)]
        ids_by_record = [
            ids
            | ({p["refresh"]["scholar_reference"]["id"]} if p["refresh"].get("scholar_reference") else set())
            for p, ids in zip((a, b), links)
        ]
        shared_id = (
            bool(links[0] or links[1]) and len(ids_by_record[0]) == 1 and ids_by_record[0] == ids_by_record[1]
        )
        shared_contact = len(keys[0]) == 1 and keys[0] == keys[1]
        conflicting = len(links[0] | links[1] | refs) > 1
        reason = "possible_name_variant"
        if jobs[i][2] and jobs[j][2] and not conflicting and (shared_id or shared_contact):
            person = dict(jobs[i][0], also_listed_as=[b["name"]])
            combined = query_person((person, jobs[i][1] + jobs[j][1], *jobs[i][2:]))
            if combined[0] is not None:
                outcomes[i] = combined
                outcomes[j] = (None, [], [], Counter(), None)
                reason = "matched_scholar_alias" if shared_id else "matched_directory_contact_alias"
        outcomes[i][2].append(
            dict(
                school=a["school_key"],
                id=a["id"],
                name=a["name"],
                other_id=b["id"],
                other_name=b["name"],
                reason=reason,
                source=b["current_appointment"]["source"],
            )
        )


def years(person, year):
    h = person["admissions"]["historical_cohorts"]
    keys = ("phd_planned", "ms_planned", "phd_offers", "ms_offers", "phd_enrolled", "ms_enrolled")
    for y in range(year - 4, year + 1):
        h.setdefault(str(y), dict.fromkeys(keys))


def query_person(job):
    p, rows, is_new, school, state, owner_count, client, date, year = job
    p = copy.deepcopy(p)
    old = p.get("current_appointment", {})
    rid = p["id"]
    k = p["school_key"]
    previous = state["decisions"].get(rid, {})
    names = names_for(p)
    events = []
    review = []
    metrics = Counter()
    source_status = {}
    scope = ""

    def event(kind, source, **kwargs):
        events.append(dict(type=kind, school=k, id=rid, name=p["name"], source=source, **kwargs))

    def flag(reason, source, **kwargs):
        review.append(dict(school=k, id=rid, name=p["name"], reason=reason, source=source, **kwargs))

    official = [r for r in rows if r["roster"] != CSR]
    cards = official + [r["supplement"] for r in official if r.get("supplement")]
    cards.extend(item for r in official for item in r.get("additional_cards",[]))
    ref = next((r for r in rows if r["roster"] == CSR), None)
    if is_new:
        best = (
            next((r for r in official if r.get("profile") and level(r.get("title"))), None)
            or next((r for r in official if r.get("profile")), None)
            or (official[0] if official else ref)
        )
        if not best:
            return None, events, review, metrics, None
        p["official_profile"] = (
            (best.get("profile") or (best.get("supplement") or {}).get("profile")) if official else None
        )
        p["personal_homepage"] = best.get("home") or (ref or {}).get("profile")
        p["roster_sources"] = list(dict.fromkeys(r["roster"] for r in rows))
        p["roster_categories"] = list(dict.fromkeys(r["section"] for r in rows if r.get("section")))
        p["scope_basis"] = "official_directory_or_program" if official else "self_report_crosscheck"
        p["first_observed"] = date
    targets = urls_for(p)
    if is_new and previous.get("result") == "future" and previous.get("source"):
        targets.setdefault(previous["source"], set()).add("appointment")
    target_pids = set()
    claims = []
    exits = []
    incoming = []
    notices = []
    leads = []
    encountered = {}
    named_profiles = set()
    profile_portraits = {}
    scholar_profiles = {}
    unlabelled_scholar_profiles = {}
    citation_reports = []
    confirmed = set()
    home_options = []
    institutional_links = set()
    for item in list(p["official_topics"]):
        if invalid_topic(item["value"]):
            p["official_topics"].remove(item)
            event(
                "research_topics_changed",
                item["source"],
                before=[item["value"]],
                after=[],
                reason="non_research_label",
            )

    def save_statements(source, quotes):
        if not quotes:
            return
        prior = [v for v in p["research_statements"] if v["source"] == source]
        keep = [
            v for v in p["research_statements"] if v["source"] != source or v.get("method") != "profile_text"
        ]
        known = {v["quote"] for v in keep if v["source"] == source}
        fresh = [dict(quote=q, source=source, method="profile_text") for q in quotes if q not in known]
        if [v for v in prior if v.get("method") == "profile_text"] != fresh:
            p["research_statements"] = keep + fresh
            event("research_statements_changed", source, before=[v["quote"] for v in prior], after=quotes)

    source_terms = {}
    discovered = []
    if ref and ref.get("profile") and normname(ref["name"]) in {normname(n) for n in names}:
        targets.setdefault(ref["profile"], set()).add("profile")
    for r in cards:
        if details:=r.get("orcid_fields"):
            p["public_registry"]=details
            for v in details["sites"]:
                targets.setdefault(v,set()).add("profile")
                home_options.append(v)
        if r.get("home"):
            targets.setdefault(r["home"], set()).add("profile")
            home_options.append(r["home"])
        u = r.get("profile")
        if u and (
            is_new
            or not p.get("official_profile")
            or not p.get("portrait")
            or not (p["research_statements"] or p["official_topics"])
            or not p["google_scholar"].get("url")
            or (r["roster"] == old.get("source") and u != p.get("official_profile"))
        ):
            targets.setdefault(u, set()).add("profile")
    visited = set()
    upgraded = {}

    def read(u, kinds, from_page=None, response=None):
        key = weburl(u)
        if not key or key in visited:
            return
        visited.add(key)
        reply = response or (client.get(key, retry=True) if isinstance(client, Client) else client.get(key))
        source_status[key] = {"status": reply.status, "result": "read" if reply.ok else reply.error}
        if getattr(client, "rendered_pages", None) and isinstance(client.rendered_pages, dict):
            info = client.rendered_pages.get(reply.url)
            if info:
                source_status[key]["javascript"] = info["status"]
        if from_page:
            source_status[key]["linked_from"] = from_page
        metrics["pages_attempted"] += 1
        if not reply.ok:
            metrics["pages_unavailable"] += 1
            # Old university directories still contain plain HTTP URLs. Try
            # the same host/path over TLS on a transport error, never downgrade
            # a URL or retry an access denial, CAPTCHA or rate limit.
            if key.startswith("http://") and "profile" in kinds and reply.status in (0, 502, 503, 504):
                secure = "https://" + key[len("http://") :]
                source_status[key]["https_retry"] = secure
                upgraded[key] = secure
                if key in institutional_links:
                    institutional_links.add(secure)
                read(secure, kinds, from_page)
            return
        if owner_count.get(key, 0) > 1:
            source_status[key]["result"] = "shared_url"
            return
        if reply.url in encountered.values():
            source_status[key]["canonical_already_read"] = True
            if urlkey(reply.url) in confirmed:
                confirmed.add(urlkey(key))
                encountered[key] = reply.url
            return
        if reply.body.startswith(b"%PDF"):
            return
        scoped = (bool(from_page) and "recruitment" in kinds) or (
            "recruitment" in kinds
            and owner_count.get(key) == 1
            and not re.search(r"/(?:academics|graduate/admissions|departments)/", key)
        )
        doc = inspect_page(
            reply.body, reply.url, names, school, linked=scoped, institutional_link=key in institutional_links
        )
        source_status[key]["identity_confirmed"] = doc.identity_confirmed
        if (from_page and "profile" in kinds and not doc.identity_confirmed) or not (doc.named or scoped):
            source_status[key]["result"] = "identity_unconfirmed"
            return
        metrics["named_or_linked_pages"] += 1
        if doc.named:
            if doc.identity_confirmed and "profile" in kinds:
                confirmed.update([urlkey(key), urlkey(reply.url)])
                save_statements(reply.url, doc.statements)
                observed = (
                    datetime.fromtimestamp(reply.checked_at, timezone.utc).date().isoformat()
                    if reply.checked_at
                    else date
                )
                for report in doc.citation_reports:
                    citation_reports.append(dict(report, observed_at=observed))
                    if report.get("id"):
                        scholar_profiles.setdefault(report["id"], reply.url)
            known_url = p.get("official_profile")
            verified_card = next(
                (
                    r
                    for r in cards
                    if urlkey(r.get("profile")) == urlkey(key)
                    and (r["roster"] == old.get("source") or not known_url)
                ),
                None,
            )
            if (
                verified_card
                and own_domain(reply.url, school)
                and (
                    not known_url
                    or (
                        urlkey(known_url) != urlkey(key)
                        and not any(urlkey(r.get("profile")) == urlkey(known_url) for r in official)
                    )
                )
            ):
                p["official_profile"] = key
                event("profile_link_changed", verified_card["roster"], before=known_url, after=key)
            if (doc.topics or doc.statements) and "profile" in kinds and doc.identity_confirmed:
                prior = [t["value"] for t in p["official_topics"] if urlkey(t["source"]) == urlkey(reply.url)]
                if set(prior) != set(doc.topics):
                    p["official_topics"] = [
                        t for t in p["official_topics"] if urlkey(t["source"]) != urlkey(reply.url)
                    ] + [dict(value=t, source=reply.url) for t in doc.topics]
                    event(
                        "research_topics_changed" if prior else "research_topics_documented",
                        reply.url,
                        before=prior,
                        after=doc.topics,
                    )
            if "profile" in kinds or "appointment" in kinds:
                named_profiles.add(reply.url)
                for uid in doc.scholar_ids:
                    scholar_profiles.setdefault(uid, reply.url)
                for uid in doc.unlabelled_scholar_ids:
                    unlabelled_scholar_profiles.setdefault(uid, reply.url)
            if "profile" in kinds and doc.portrait:
                profile_portraits[reply.url] = doc.portrait
            if key not in p["person_pages_read"] and "profile" in kinds:
                p["person_pages_read"].append(key)
            if doc.current:
                claims.append((reply.url, doc.current))
            if doc.end and doc.identity_confirmed:
                exits.append((reply.url, doc.end, doc.end_reason))
            if doc.pending:
                incoming.append((reply.url, doc.pending))
            if "profile" in kinds or "appointment" in kinds:
                target_pids.update(doc.pids)
            if from_page is None:
                for v in doc.join_links[:3]:
                    discovered.append((v, "recruitment", key))
                if (
                    "profile" in kinds
                    and doc.identity_confirmed
                    and (own_domain(reply.url, school) or urlkey(key) == urlkey(p.get("official_profile")))
                ):
                    for v in doc.home_links[:2]:
                        if own_domain(reply.url, school):
                            institutional_links.add(v)
                        home_options.append(v)
                        discovered.append((v, "profile", key))
        if "profile" in kinds or "recruitment" in kinds or "appointment" in kinds:
            vs, ls = parse_notices(doc, reply.url, year, date)
            notices.extend(vs)
            leads.extend(ls)
        if doc.named or scoped:
            from .evidence import DEGREES

            terms = {
                (d, int(y))
                for line in doc.passages
                for y in re.findall(r"\b20\d{2}\b", line)
                for d, pat in DEGREES.items()
                if re.search(pat, line, re.I)
            }
            source_terms[key] = terms
            source_terms[reply.url] = terms
        encountered[key] = reply.url

    for u, kinds in targets.items():
        read(u, kinds)
    for u, kind, parent in discovered:
        read(u, {kind}, parent)
    prior_home = weburl(p.get("personal_homepage"))
    if prior_home in upgraded and urlkey(upgraded[prior_home]) in confirmed:
        p["personal_homepage"] = encountered.get(upgraded[prior_home], upgraded[prior_home])
    if urlkey(p.get("personal_homepage")) not in confirmed or urlkey(p.get("personal_homepage")) == urlkey(
        p.get("official_profile")
    ):
        for v in home_options:
            if urlkey(v) in confirmed and urlkey(v) != urlkey(p.get("official_profile")):
                p["personal_homepage"] = encountered.get(weburl(v), v)
                break
    # UCSD's CSE faculty list links to contact cards that often have no rank.
    # A name-based URL is only a lookup candidate. Require independent evidence
    # of the same person's name, school, department and professorial role.
    if (
        k == "ucsd"
        and is_new
        and not claims
        and any(
            r.get("section") in ("Faculty", "Department Leadership")
            and r.get("roster") == "https://cse.ucsd.edu/people/faculty-profiles"
            and urlkey(r.get("profile")) in confirmed
            for r in official
        )
    ):
        from .profile_fields import ucsd_appointment

        words = p["name"].split()
        if len(words) >= 2 and all(len(normname(word)) > 1 for word in (words[0], words[-1])):
            url = "https://profiles.ucsd.edu/" + normname(words[0]) + "." + normname(words[-1])
            if url not in visited:
                reply = client.get(url)
                title = ucsd_appointment(reply, names)
                if title:
                    claims.append((reply.url, title))
                    read(url, {"appointment"}, response=reply)
                    p["person_pages_read"].append(url)
                else:
                    source_status[url] = dict(
                        status=reply.status,
                        result=reply.error or "appointment_unconfirmed",
                        identity_confirmed=False,
                    )
                    metrics["pages_attempted"] += 1
                source_status[url]["lookup_method"] = "name_in_ucsd_register"
    ranked = [
        r for r in official if (level(r.get("title")) or r.get("listed_member")) and not inactive(r.get("title"), r.get("section") or "")
    ]
    ended = [
        (r["roster"], r.get("title") or r.get("section"), inactive(r.get("title"), r.get("section") or ""))
        for r in official
        if inactive(r.get("title"), r.get("section") or "") in ("retired", "deceased", "departed")
    ]
    if (ended or exits) and ranked and (ended or not all(own_domain(u, school) for u, _, _ in exits)):
        flag("conflicting_appointment_evidence", (ended or exits)[0][0], text=(ended or exits)[0][1])
        ended = []
        exits = []
    if ended or exits:
        src, quote, reason = (exits or ended)[0]
        if not is_new:
            event("appointment_ended", src, reason=reason, evidence=quote, before=old, after=reason)
            return None, events, review, metrics, None
        flag(reason, src, text=quote)
        return None, events, review, metrics, None
    if is_new:
        card_future = next(
            (
                r
                for r in official
                if re.search(
                    r"\bincoming\b|(?:will join|joining|starting)\b.{0,22}20\d{2}", r.get("bio") or "", re.I
                )
            ),
            None,
        )
        if card_future:
            flag("announced_future", card_future["roster"], text=card_future["bio"][:400])
            return None, events, review, metrics, None
        if ranked and any(own_domain(u, school) for u, _ in claims):
            # Older announcements may still be on an otherwise current academic homepage.
            incoming = [
                (u, q)
                for u, q in incoming
                if max((int(y) for y in re.findall(r"\b20\d{2}\b", q)), default=year) >= year
            ]
        if incoming or any(inactive(r.get("title"), r.get("section") or "") == "future" for r in official):
            flag("announced_future", incoming[0][0] if incoming else official[0]["roster"])
            return None, events, review, metrics, None
        if previous.get("result") == "future" and not any(
            urlkey(u) == urlkey(previous.get("source")) and level(q) for u, q in claims
        ):
            flag("arrival_to_confirm", previous["source"])
            return None, events, review, metrics, None
        if not ranked and not claims:
            flag("current_appointment_unverified", p["roster_sources"][0])
            return None, events, review, metrics, None
        if (
            not ranked
            and official
            and all(role("", r.get("section") or "") == "affiliate_or_adjunct" for r in official)
        ):
            if not any(own_domain(u, school) and level(q) for u, q in claims):
                flag("affiliate_primary_to_confirm", official[0]["roster"])
                return None, events, review, metrics, None
        if not official:
            flag(
                "csrankings_needs_current_university_roster",
                p["roster_sources"][0],
                homepage=p.get("personal_homepage"),
            )
            return None, events, review, metrics, None
        if not ranked and any(
            re.search(r"affiliated[-/]fac|/former[-/]", r.get("profile") or "", re.I) for r in official
        ):
            flag(
                "affiliate_needs_current_primary_appointment",
                official[0]["roster"],
                profile=p.get("official_profile"),
            )
            return None, events, review, metrics, None
        if ranked:
            r = ranked[0]
            t = r["title"]
            u = r.get("rank_source") or r["roster"]
            q = t
            method = (
                "university_appointment_register"
                if r.get("parser") == "institutional_appointments"
                else "department_directory"
            )
            scope = r.get("section") or ""
            if role(t, scope) in ("affiliate_or_adjunct", "visiting_or_on_leave") and not any(
                re.search(school["school_pattern"], v, re.I) and re.search("professor", v, re.I)
                for _, v in claims
            ):
                flag("affiliate_primary_to_confirm", u)
                return None, events, review, metrics, None
        else:
            u, q = claims[0]
            m = re.search(
                r"(?:(?:teaching|clinical|research|assistant|associate|adjunct|visiting|distinguished|full)\s+)*professor",
                q,
                re.I,
            )
            t = m[0] if m else "Professor"
            method = "named_faculty_profile"
        p["current_appointment"] = dict(
            status="current",
            as_of=date,
            school=p["school"],
            title=t,
            source=u,
            quote=q,
            method=method,
            corroborating_sources=[
                v for v in dict.fromkeys([z[0] for z in claims] + p["roster_sources"]) if v != u
            ][:5],
        )
        p["title"] = {"value": t, "source": u}
        p["role_group"] = role(t, scope)
        if ranked and ranked[0].get("listed_member"):
            p["role_group"]="program_faculty_unspecified"
            p["current_appointment"].update(method="graduate_faculty_roster",quote="Faculty")
        if ref:
            ent = ref["csr"]
            p["csrankings"] = {
                "listed_name": ent["name"],
                "affiliation": ent["affiliation"],
                "source": "https://csrankings.org/",
                "homepage": ent.get("homepage"),
                "conference_topics": [],
            }
            if not official:
                p["supplement_affiliation_evidence"] = q
        if ranked and ranked[0].get("appointment_start_date"):
            p["current_appointment"]["effective_from"] = ranked[0]["appointment_start_date"]
        event(
            "first_verified_in_directory", u, title=t, evidence=q, before=None, after=p["current_appointment"]
        )
    else:
        prior_t = old["title"]
        best = next((r for r in ranked if r["roster"] == old["source"]), None)
        if (
            not best
            and len({(level(r["title"]), role(r["title"], r.get("section") or "")) for r in ranked}) == 1
        ):
            best = ranked[0]
        if best and old.get("source") == best["roster"] and best["title"] == old["title"]:
            old["last_confirmed"] = date
        if best and level(prior_t) == level(best["title"]):
            old["last_directory_check"] = date
        if best and level(prior_t) and level(best["title"]) != level(prior_t):
            keys = state["seen"].get(normname(p["name"]), [])
            if best["title"] not in keys and len({level(x["title"]) for x in ranked}) == 1:
                t = best["title"]
                u = best["roster"]
                event("title_changed", u, before=prior_t, after=t)
                p["title"] = {"source": u, "value": t}
                old.update(title=t, source=u, quote=t, as_of=date, method="department_directory")
                p["role_group"] = role(t, best.get("section") or "")
            elif best["title"] not in keys:
                flag("conflicting_title", best["roster"], before=prior_t, after=best["title"])
        if not ranked and not claims:
            flag("current_role_not_reconfirmed", old["source"])
    prior_portrait = p.get("portrait")
    portrait = prior_portrait if usable_photo((prior_portrait or {}).get("url")) else None
    for r in cards:
        if r["roster"] not in p["roster_sources"]:
            p["roster_sources"].append(r["roster"])
        if r.get("bio") and not p["research_statements"]:
            save_statements(r["roster"], research(None, [r["bio"]], [])[1])
        topics = [
            {"value": t, "source": r["roster"]}
            for t in r.get("topics", [])
            if 2 <= len(t) < 150 and not invalid_topic(t) and not re.search("faculty directory", t, re.I)
        ]
        if topics:
            prior = [t for t in p["official_topics"] if t["source"] == r["roster"]]
            if {x["value"] for x in prior} != {x["value"] for x in topics}:
                p["official_topics"] = [
                    x for x in p["official_topics"] if x["source"] != r["roster"]
                ] + topics
                event(
                    "research_topics_changed",
                    r["roster"],
                    before=[x["value"] for x in prior],
                    after=[x["value"] for x in topics],
                )
        if usable_photo(r.get("portrait")):
            if not portrait or portrait["source"] == r["roster"]:
                portrait = {"url": r["portrait"], "source": r["roster"]}
    if profile_portraits:
        primary = max(
            profile_portraits,
            key=lambda url: (urlkey(url) == urlkey(p.get("official_profile")), own_domain(url, school)),
        )
        if (
            not portrait
            or portrait["source"] == primary
            or not usable_photo(portrait["url"])
            or not portrait["url"].startswith("https://")
        ):
            portrait = {"url": profile_portraits[primary], "source": primary}
    if portrait != prior_portrait:
        p["portrait"] = portrait
        event("photo_changed", (portrait or prior_portrait)["source"], before=prior_portrait, after=portrait)
    records = p["admissions"]
    oldnotices = records["verified_notices"]
    years(p, year)

    def identity(n):
        return (
            n.get("degree"),
            n.get("year"),
            n.get("term_label", "").split(" ")[0].lower()
            if (n.get("term_label") or "").split(" ")[0].lower() in ("spring", "summer", "winter")
            else "fall",
            urlkey(n.get("source")),
        )

    current = defaultdict(list)
    for n in notices:
        current[identity(n)].append(n)
    for key, xs in current.items():
        distinct = {(n["status"], n["planned_min"], n["planned_max"]) for n in xs}
        if len(distinct) > 1:
            flag(
                "conflicting_recruitment_statements",
                xs[0]["source"],
                quotes=list(dict.fromkeys(n["note"] for n in xs))[:4],
            )
            continue
        n = xs[0]
        prior = next((x for x in oldnotices if identity(x) == key), None)
        if n["degree"] == "summer":
            if n["status"] == "looking":
                su = records.get("summer_or_visiting") or {}
                value = {
                    "note": n["note"],
                    "source": n["source"],
                    "status": "term_specific_interns",
                    "term_label": n["term_label"],
                    "observed_at": date,
                }
                if su.get("note") != value["note"]:
                    records["summer_or_visiting"] = value
                    event("summer_notice", n["source"], after=n)
            elif (records.get("summer_or_visiting") or {}).get("source") == n["source"]:
                records["summer_or_visiting"] = None
                event("summer_recruitment_closed", n["source"], evidence=n["note"])
            continue
        if (
            prior
            and prior["status"] == n["status"]
            and n["planned_min"] is None
            and n["planned_max"] is None
            and (prior.get("planned_min") is not None or prior.get("planned_max") is not None)
        ):
            prior.setdefault(
                "quota_last_confirmed",
                prior.get("last_confirmed") or prior.get("observed_at") or p.get("as_of"),
            )
            prior["quota_needs_recheck"] = True
            flag(
                "quota_no_longer_explicit",
                n["source"],
                degree=n["degree"],
                year=n["year"],
                prior_min=prior.get("planned_min"),
                prior_max=prior.get("planned_max"),
            )
            continue
        compatible_status = prior and (
            prior["status"] == n["status"]
            or (prior["status"] in ("announced", "confirmed_recruiting") and n["status"] == "looking")
        )
        if compatible_status and all(prior.get(key) == n.get(key) for key in ("planned_min", "planned_max")):
            prior["last_confirmed"] = date
            prior.pop("quota_needs_recheck", None)
            prior.pop("needs_recheck", None)
            continue
        if prior:
            oldnotices.remove(prior)
        oldnotices.append(n)
        event("recruitment_changed" if prior else "recruitment_found", n["source"], before=prior, after=n)
        if (
            n["year"] <= year
            and n["degree"] in ("PhD", "MS")
            and n["year"] >= year - 4
            and n["planned_min"] is not None
            and n["planned_min"] == n["planned_max"]
            and n["status"] == "looking"
        ):
            cohort = records["historical_cohorts"][str(n["year"])]
            cohort[n["degree"].lower() + "_planned"] = {
                "value": n["planned_min"],
                "source": n["source"],
                "quote": n["note"],
            }
    for prior in list(oldnotices):
        if (
            identity(prior) in current
            or prior.get("method") == "department_recruitment_list"
            or prior.get("status") == "historical_intent"
        ):
            continue
        if not prior.get("method") and (
            prior.get("source") not in source_terms
            or (prior.get("degree"), prior.get("year")) in source_terms[prior["source"]]
        ):
            continue
        if weburl(prior["source"]) in encountered or prior["source"] in encountered.values():
            if not prior.get("needs_recheck"):
                event(
                    "recruitment_unconfirmed",
                    prior["source"],
                    before=copy.deepcopy(prior),
                    after={"year": prior["year"], "degree": prior["degree"], "needs_recheck": True},
                )
            prior["needs_recheck"] = True
            flag(
                "recruitment_notice_no_longer_found",
                prior["source"],
                year=prior["year"],
                degree=prior["degree"],
            )
    for n in leads:
        if (
            n["quote"] not in {x.get("quote") for x in records["dated_evidence_for_review"]}
            and len(records["dated_evidence_for_review"]) < 12
        ):
            records["dated_evidence_for_review"].append(n)
            flag("recruitment_statement_to_review", n["source"], quote=n["quote"])
    # Known values retain their own provenance. A directory sighting does not renew a manual quota.
    name_keys = {normname(name) for name in names}
    reference_ids = {
        row["csr"]["scholarid"]
        for row in rows
        if row["roster"] == CSR
        and normname(row["name"]) in name_keys
        and valid_profile_id(row["csr"].get("scholarid"))
    }
    if len(reference_ids) == 1:
        for uid in reference_ids & unlabelled_scholar_profiles.keys():
            scholar_profiles.setdefault(uid, unlabelled_scholar_profiles[uid])
    p["refresh"] = {
        "attempted_on": date,
        "official_directory_seen": bool(official),
        "named_pages_read": sorted(set(encountered.values())),
        "named_profile_pages": sorted(named_profiles),
        "scholar_profiles": scholar_profiles,
        "citation_reports": citation_reports,
        "scholar_reference": {"id": next(iter(reference_ids)), "source": CSR}
        if len(reference_ids) == 1
        else None,
        "current_role_reconfirmed": bool(ranked or claims),
        "source_attempts": source_status,
    }
    if official or claims or events:
        p["as_of"] = date
    pid = None
    if not p["dblp"] and not p.get("dblp_candidate_for_review") and len(target_pids) == 1:
        pid = next(iter(target_pids))
    elif len(target_pids) > 1:
        flag(
            "multiple_dblp_links",
            p.get("personal_homepage") or p.get("official_profile"),
            pids=sorted(target_pids),
        )
    return p, events, review, metrics, pid
