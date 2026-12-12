from __future__ import annotations

import copy
import hashlib
import re
from collections import Counter, defaultdict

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
from .net import clean, weburl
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
            rid, names_for(p) + [cs.get("listed_name")], [p.get("official_profile"), p.get("personal_homepage")]
        )
    grouped = defaultdict(list)
    review = []
    candidates = {}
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
            if len(active) == 1 and all(decisions.get(r, {}).get("result") == "duplicate" for r in hit - active):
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
    ref = next((r for r in rows if r["roster"] == CSR), None)
    if is_new:
        best = (
            next((r for r in official if r.get("profile") and level(r.get("title"))), None)
            or next((r for r in official if r.get("profile")), None)
            or (official[0] if official else ref)
        )
        if not best:
            return None, events, review, metrics, None
        p["official_profile"] = best.get("profile") if official else None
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
    source_terms = {}
    discovered = []
    if is_new and ref and ref.get("profile"):
        targets.setdefault(ref["profile"], set()).add("profile")
    for r in official:
        u = r.get("profile")
        if u and (
            is_new
            or not p.get("official_profile")
            or (r["roster"] == old.get("source") and u != p.get("official_profile"))
        ):
            targets.setdefault(u, set()).add("profile")
    visited = set()

    def read(u, kinds, from_page=None):
        key = weburl(u)
        if not key or key in visited:
            return
        visited.add(key)
        reply = client.get(key)
        source_status[key] = {"status": reply.status, "result": "read" if reply.ok else reply.error}
        metrics["pages_attempted"] += 1
        if not reply.ok:
            metrics["pages_unavailable"] += 1
            return
        if owner_count.get(key, 0) > 1:
            return
        if reply.url in encountered.values():
            source_status[key]["canonical_already_read"] = True
            return
        if reply.body.startswith(b"%PDF"):
            return
        scoped = (bool(from_page) and "recruitment" in kinds) or (
            "recruitment" in kinds
            and owner_count.get(key) == 1
            and not re.search(r"/(?:academics|graduate/admissions|departments)/", key)
        )
        doc = inspect_page(reply.body, reply.url, names, school, linked=scoped)
        if not (doc.named or scoped):
            return
        metrics["named_or_linked_pages"] += 1
        if doc.named:
            known_url = p.get("official_profile")
            verified_card = next(
                (
                    r
                    for r in official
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
            if doc.topics and "profile" in kinds and (own_domain(reply.url, school) or doc.identity_confirmed):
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
            if "profile" in kinds and doc.portrait:
                profile_portraits[reply.url] = doc.portrait
            if "profile" in kinds and from_page and not p.get("personal_homepage"):
                p["personal_homepage"] = reply.url
            if key not in p["person_pages_read"] and "profile" in kinds:
                p["person_pages_read"].append(key)
            if doc.current:
                claims.append((reply.url, doc.current))
            if doc.end:
                exits.append((reply.url, doc.end, doc.end_reason))
            if doc.pending:
                incoming.append((reply.url, doc.pending))
            if "profile" in kinds or "appointment" in kinds:
                target_pids.update(doc.pids)
            if from_page is None:
                for v in doc.join_links[:3]:
                    discovered.append((v, "recruitment", key))
                if "profile" in kinds and (
                    not p.get("personal_homepage")
                    or (doc.identity_confirmed and urlkey(key) == urlkey(p.get("official_profile")))
                ):
                    for v in doc.home_links[:1]:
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
    ranked = [
        r for r in official if level(r.get("title")) and not inactive(r.get("title"), r.get("section") or "")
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
            u = r["roster"]
            q = t
            method = (
                "university_appointment_register"
                if r.get("parser") == "institutional_appointments"
                else "department_directory"
            )
            scope = r.get("section") or ""
            if role(t, scope) in ("affiliate_or_adjunct", "visiting_or_on_leave") and not any(
                re.search(school["school_pattern"], v, re.I) and re.search("professor", v, re.I) for _, v in claims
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
        event("first_verified_in_directory", u, title=t, evidence=q, before=None, after=p["current_appointment"])
    else:
        prior_t = old["title"]
        best = next((r for r in ranked if r["roster"] == old["source"]), None)
        if not best and len({(level(r["title"]), role(r["title"], r.get("section") or "")) for r in ranked}) == 1:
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
    portrait = prior_portrait
    for r in official:
        if r["roster"] not in p["roster_sources"]:
            p["roster_sources"].append(r["roster"])
        topics = [
            {"value": t, "source": r["roster"]}
            for t in r.get("topics", [])
            if 2 < len(t) < 150 and not re.search("click here|faculty directory", t, re.I)
        ]
        if topics:
            prior = [t for t in p["official_topics"] if t["source"] == r["roster"]]
            if {x["value"] for x in prior} != {x["value"] for x in topics}:
                p["official_topics"] = [x for x in p["official_topics"] if x["source"] != r["roster"]] + topics
                event(
                    "research_topics_changed",
                    r["roster"],
                    before=[x["value"] for x in prior],
                    after=[x["value"] for x in topics],
                )
        if r.get("portrait") and not re.search(
            r"placeholder|no[_-]?(?:image|photo)|default|logo|blank|silhouette|fallback|no[-_]?profile|unknown[-_]?person",
            r["portrait"],
            re.I,
        ):
            if not portrait or portrait["source"] == r["roster"]:
                portrait = {"url": r["portrait"], "source": r["roster"]}
    if profile_portraits:
        primary = max(
            profile_portraits,
            key=lambda url: (urlkey(url) == urlkey(p.get("official_profile")), own_domain(url, school)),
        )
        if own_domain(primary, school) or not portrait or portrait["source"] == primary:
            portrait = {"url": profile_portraits[primary], "source": primary}
    if portrait != prior_portrait:
        p["portrait"] = portrait
        event("photo_changed", portrait["source"], before=prior_portrait, after=portrait)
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
                "quota_last_confirmed", prior.get("last_confirmed") or prior.get("observed_at") or p.get("as_of")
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
            flag("recruitment_notice_no_longer_found", prior["source"], year=prior["year"], degree=prior["degree"])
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
        if row["roster"] == CSR and normname(row["name"]) in name_keys
        and valid_profile_id(row["csr"].get("scholarid"))
    }
    p["refresh"] = {
        "attempted_on": date,
        "official_directory_seen": bool(official),
        "named_pages_read": sorted(set(encountered.values())),
        "named_profile_pages": sorted(named_profiles),
        "scholar_profiles": scholar_profiles,
        "scholar_reference": {"id": next(iter(reference_ids)), "source": CSR} if len(reference_ids) == 1 else None,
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
