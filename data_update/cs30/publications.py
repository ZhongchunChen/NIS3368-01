"""Traceable non-DBLP papers. Always retain the independent DBLP ledger."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import unquote

from .campus_details import register_url, registry_record
from .citation_sources import Source, chunks, name_matches
from .editions import canonicalize, families, is_preprint
from .identity import strict_byline
from .net import clean, weburl, writejson

SUPPLIERS = ("dblp", "crossref", "openalex", "semantic_scholar", "homepage", "orcid")
NOISE = re.compile(
    r"^(?:editorial(?: note)?|erratum|publisher.s note|corrigendum|addendum|correction to|preface|foreword|reviewers|proceedings of|program committee|author index|table of contents|front matter|back matter|retracted|withdrawn|invited talk|supplementary material|supplemental material|dataset for|data for|open access|pdf|paper|arxiv|slides|project page|code|publications?|abstract|home|link|bibtex)\b",
    re.I,
)
ARXIV = re.compile(
    r"(?:arxiv(?:\.org/(?:abs|pdf)/|[.:/]\s*))(\d{4}\.\d{4,5})(?:v\d+)?", re.I
)
DOI = re.compile(
    r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[^\s?#]+)$", re.I
)


def norm_title(value):
    return "".join(
        c for c in unicodedata.normalize("NFKD", value or "").casefold() if c.isalnum()
    )


def canonical_doi(raw):
    # ORCID/BibTeX exports sometimes escape the chapter separator as TeX.
    # Retain the source evidence, normalize only this escape for DOI links.
    m = DOI.fullmatch(unquote(clean(raw)).replace(r"\_", "_"))
    if not m:
        return None
    value = m[1].lower().rstrip(".,;")
    return value if 8 < len(value) <= 230 else None


def acceptable(title):
    return (
        8 <= len(title) <= 512
        and len(norm_title(title)) >= 7
        and not NOISE.search(title)
        and not re.search(r"https?://|@|^(\d+|[\W_]+)$", title)
    )


def evidence(provider, url, **detail):
    return {"source": provider, "url": url, **detail}


def make(title, year, venue, url, kind, proof, start, end, doi=None):
    title = clean(title).rstrip(".")
    if (
        not acceptable(title)
        or not str(year).isdigit()
        or not start <= int(year) <= end
        or not weburl(url)
    ):
        return None
    venue = clean(venue)[:240]
    doi = canonical_doi(doi or url)
    if (
        doi
        and re.match(r"^https?://(?:dx\.)?doi\.org/", url, re.I)
        and r"\_" in unquote(url)
    ):
        proof = dict(proof, original_locator=url)
        url = "https://doi.org/" + doi
    if (
        kind == "preprint"
        or re.search(r"\barxiv\b|^corr$|^biorxiv|^medrxiv", venue, re.I)
        or (doi and doi.startswith("10.48550/arxiv.") and not venue)
    ):
        kind = "preprint"
    return dict(
        title=title,
        year=int(year),
        venue=venue,
        url=url,
        kind=kind,
        doi=doi,
        proof=proof,
    )


def oa_work(item, uid, p, start, end, day):
    wid = (item.get("id") or "").split("/")[-1]
    if (
        not re.fullmatch(r"W\d+", wid)
        or item.get("is_retracted")
        or (item.get("publication_date") or "") > day
    ):
        return
    typ = item.get("type")
    if typ not in ("conference-paper", "article", "review", "preprint"):
        return
    owner = [
        a
        for a in item.get("authorships") or []
        if ((a.get("author") or {}).get("id") or "").split("/")[-1] == uid
    ]
    if len(owner) != 1:
        return
    own = owner[0]
    author = (own.get("author") or {}).get("display_name")
    raw = clean(own.get("raw_author_name"))
    if not name_matches(p, [author, raw]):
        return
    if raw and not strict_byline(p, raw):
        return
    loc = item.get("primary_location") or {}
    source = loc.get("source") or {}
    venue = source.get("display_name") or ""
    rec = "https://openalex.org/" + wid
    doi = canonical_doi(item.get("doi"))
    if (
        typ == "preprint"
        or source.get("type") == "repository"
        or re.search(r"arxiv|biorxiv|medrxiv", venue, re.I)
    ):
        kind = "preprint"
    elif (
        source.get("type") in ("journal", "conference", "book series")
        or loc.get("version") == "publishedVersion"
        and venue
    ):
        kind = "published"
    else:
        kind = "other"
    result = make(
        item.get("title"),
        item.get("publication_year"),
        venue,
        "https://doi.org/" + doi if doi else rec,
        kind,
        evidence(
            "openalex",
            rec,
            author_id=uid,
            author=raw or author,
            type=typ,
            authorship="matched_id_and_name",
        ),
        start,
        end,
        doi,
    )
    if result:
        result["byline"] = [
            (
                a.get("raw_author_name")
                or (a.get("author") or {}).get("display_name")
                or ""
            )
            for a in (item.get("authorships") or [])[:40]
        ]
        # A database may show an arXiv DOI even when it lists a separate
        # publisher landing page. Keep both, never synthesize the second DOI.
        if kind == "published" and (is_preprint(result) or not doi):
            for alt in [loc, *(item.get("locations") or [])]:
                landing = weburl(alt.get("landing_page_url"))
                if not landing or alt.get("version") != "publishedVersion":
                    continue
                if (alt.get("source") or {}).get("type") not in (
                    "journal",
                    "conference",
                    "book series",
                ):
                    continue
                if is_preprint({"url": landing}):
                    continue
                result["proof"]["alternate_url"] = result["url"]
                result["url"] = landing
                result["proof"]["publisher_url"] = landing
                break
        result["_institutions"] = [
            v["id"].split("/")[-1] for v in own.get("institutions") or [] if v.get("id")
        ]
        result["_peers"] = [
            v
            for a in item.get("authorships") or []
            if (v := ((a.get("author") or {}).get("id") or "").split("/")[-1]) != uid
            and re.fullmatch("A[0-9]+", v)
        ]
    return result


def openalex_works(records, client, day, max_pages=20, workers=4):
    mapping = {
        a["author_id"]: rid
        for rid, p in records.items()
        if (a := p.get("citation_metrics", {}).get("openalex", {}))
        and a.get("status") == "verified"
    }
    # Split profiles are discovery leads only. Never attach their citation
    # totals to a professor or issue an unbounded search for a common name.
    primary = set(mapping)
    candidates = defaultdict(set)
    for rid, p in records.items():
        m = p.get("citation_metrics", {}).get("openalex", {})
        if m.get("status") in (
            "verified",
            "shared_author_id",
            "conflicting_paper_identity",
        ):
            continue
        options = p.get("refresh", {}).get("openalex_work_candidates") or {}
        if 1 <= len(options) <= 5:
            for uid in options:
                if re.fullmatch("A[0-9]+", uid) and uid not in primary:
                    candidates[uid].add(rid)
    mapping.update(
        {
            uid: next(iter(owners))
            for uid, owners in candidates.items()
            if len(owners) == 1
        }
    )
    end = int(day[:4])
    start = end - 4
    out = defaultdict(list)
    # Keep the query cohorts stable if a staged run adds a late faculty member.
    # The journal is private to this invocation. Match each returned ID again.
    journal = (
        client.path
        / "citations"
        / hashlib.sha256(client.run.encode()).hexdigest()[:16]
        / f"work-batches-{day}.json"
    )
    journal.parent.mkdir(exist_ok=True, parents=True)
    groups = json.loads(journal.read_text()) if journal.exists() else []
    known = {uid for batch in groups for uid in batch}
    groups.extend(chunks(sorted(set(mapping) - known), 14))
    writejson(journal, groups)
    groups = [g for g in groups if any(uid in mapping for uid in g)]
    halted = Event()

    def run(batches):
        api = Source("openalex", client)
        api.budget = 0.080
        api.gap = 0.5
        found = defaultdict(list)
        log = Counter()

        def download(group, pages, solo=False):
            filter_value = (
                "authorships.author.id:"
                + "|".join(group)
                + f",publication_year:{start}-{end},type:article|conference-paper|preprint|review,is_retracted:false"
            )
            params = dict(
                filter=filter_value,
                sort="publication_date:desc",
                per_page=200 if not solo else 40,
                select="id,title,publication_year,publication_date,type,doi,authorships,primary_location,locations,is_retracted",
            )
            cursor = "*"
            total = 0
            for page in range(pages):
                query = (
                    {**params, "cursor": cursor}
                    if cursor != "*" or api_key_present
                    else params
                )
                if halted.is_set():
                    api.stop = api.stop or "paused"
                raw = api.call("works", query)
                if api.stop:
                    halted.set()
                if not raw or not isinstance(raw, dict):
                    log["failed_pages"] += 1
                    break
                result = raw.get("results") or []
                meta = raw.get("meta", {})
                total += len(result)
                log["pages"] += 1
                for w in result:
                    uids = {
                        ((a.get("author") or {}).get("id") or "").split("/")[-1]
                        for a in w.get("authorships") or []
                    }
                    for uid in uids.intersection(group).intersection(mapping):
                        person = records[mapping[uid]]
                        row = oa_work(w, uid, person, start, end, day)
                        if row:
                            if uid not in primary:
                                row["proof"]["candidate_only"] = True
                            found[uid].append(row)
                if total >= meta.get("count", len(result)) or not result:
                    break
                cursor = meta.get("next_cursor")
                if not cursor or not api_key_present or page == pages - 1:
                    log["incomplete_batches"] += 1
                    if not solo:
                        for uid in group:
                            if uid in mapping and not any(
                                r["kind"] == "published" for r in found[uid]
                            ):
                                download([uid], 1, True)
                    break

        api_key_present = "Authorization" in api.session.headers
        try:
            for n, group in enumerate(batches, 1):
                download(group, max_pages)
                if n % 10 == 0:
                    print(
                        "works batches",
                        n,
                        "of",
                        len(batches),
                        len(found),
                        dict(api.calls),
                        flush=True,
                    )
        finally:
            api.session.close()
        return found, log, api.calls, api.stop

    summary = Counter()
    calls = Counter()
    workers = max(1, min(4, workers))
    with ThreadPoolExecutor(workers) as pool:
        for found, log, traffic, stop in pool.map(
            run, [groups[i::workers] for i in range(workers)]
        ):
            summary.update(log)
            calls.update(traffic)
            if stop:
                summary[stop] += 1
            for uid, entries in found.items():
                out[mapping[uid]].extend(entries)
    return out, dict(
        requested_profiles=len(primary),
        additional_author_candidates=len(mapping) - len(primary),
        matched_profiles=len(out),
        calls=dict(calls),
        check=dict(summary),
        page_limit=max_pages,
    )


def semantic_works(records, client, day, *, api=None):
    own_session = api is None
    api = api or Source("semantic_scholar", client)
    end = int(day[:4])
    start = end - 4
    owners = {
        m["author_id"]: rid
        for rid, p in records.items()
        if (m := p.get("citation_metrics", {}).get("semantic_scholar", {}))
        and m.get("status") == "verified"
    }
    out = defaultdict(list)
    params = {
        "fields": "name,externalIds,papers.title,papers.year,papers.url,papers.venue,papers.externalIds,papers.authors,papers.publicationTypes"
    }
    for batch in chunks(sorted(owners), 6):
        result = api.call("author/batch", params, {"ids": batch})
        if not isinstance(result, list):
            continue
        for a in result:
            if not a or (uid := str(a.get("authorId", ""))) not in batch:
                continue
            p = records[owners[uid]]
            if not name_matches(
                p, [a.get("name"), *((a.get("externalIds") or {}).get("DBLP") or [])]
            ):
                continue
            for w in a.get("papers") or []:
                wid = w.get("paperId") or ""
                if not re.fullmatch("[0-9a-fA-F]{40}", wid):
                    continue
                authors = w.get("authors") or []
                if not any(str(x.get("authorId")) == uid for x in authors):
                    continue
                tags = set(w.get("publicationTypes") or [])
                if tags & {
                    "Dataset",
                    "Patent",
                    "Editorial",
                    "Erratum",
                    "Book",
                    "LettersAndComments",
                }:
                    continue
                ext = w.get("externalIds") or {}
                doi = canonical_doi(ext.get("DOI"))
                kind = (
                    "published"
                    if tags & {"Conference", "JournalArticle", "Review"}
                    and w.get("venue")
                    else "preprint"
                    if ext.get("ArXiv")
                    else "other"
                )
                u = "https://www.semanticscholar.org/paper/" + wid
                entry = make(
                    w.get("title"),
                    w.get("year"),
                    w.get("venue"),
                    "https://doi.org/" + doi if doi else u,
                    kind,
                    evidence(
                        "semantic_scholar",
                        u,
                        author_id=uid,
                        author=a.get("name"),
                        authorship="author_and_paper_id",
                        arxiv=ext.get("ArXiv"),
                    ),
                    start,
                    end,
                    doi,
                )
                if entry:
                    entry["byline"] = [a.get("name") or "" for a in authors[:40]]
                    out[p["id"]].append(entry)
    if own_session:
        api.session.close()
    return out, dict(
        requested_profiles=len(owners),
        matched_profiles=len(out),
        calls=dict(api.calls),
        stop=api.stop,
    )


def registry_works(records, ids, client, day):
    """A named registry record also needs a linked ORCID or employment match."""
    from .author_index import school_match
    from .citation_sources import orcid

    end = int(day[:4])
    owners = defaultdict(set)
    for rid in records:
        for code in ids[rid].get("orcid", {}):
            if orcid(code):
                owners[code].add(rid)
    out = defaultdict(list)
    log = Counter()
    for code, rids in sorted(owners.items()):
        if len(rids) != 1:
            continue
        rid = next(iter(rids))
        p = records[rid]
        m = p.get("citation_metrics", {}).get("openalex", {})
        if m.get("status") == "verified" and not p.get("public_registry"):
            continue
        if len(ids[rid]["orcid"]) != 1:
            continue
        url = register_url(code)
        rec = registry_record(client.get(url), code, p)
        if not rec:
            continue
        log["name_matched"] += 1
        source = ids[rid]["orcid"][code]
        data = rec.get("activities-summary") or {}
        match = (
            m.get("status") == "verified" and m.get("evidence", {}).get("id") == code
        )
        if source in p.get("refresh", {}).get("named_profile_pages", []):
            match = True
        for g in (data.get("employments") or {}).get("affiliation-group", []):
            for entry in g.get("summaries", []):
                employment = entry.get("employment-summary") or {}
                school = (employment.get("organization") or {}).get("name") or ""
                if school_match(p["school_key"], school) and not employment.get(
                    "end-date"
                ):
                    match = True
        if not match:
            continue
        log["supported"] += 1
        for group in (data.get("works") or {}).get("group", []):
            for work in group.get("work-summary") or []:
                ty = work.get("type")
                if (
                    ty not in ("journal-article", "conference-paper", "preprint")
                    or work.get("visibility") != "public"
                ):
                    continue
                dt = work.get("publication-date") or {}
                stamp = [
                    (dt.get(k) or {}).get("value") for k in ("year", "month", "day")
                ]
                if not stamp[0] or "-".join(str(v or 1).zfill(2) for v in stamp) > day:
                    continue
                doi = next(
                    (
                        canonical_doi(t.get("external-id-value"))
                        for t in (work.get("external-ids") or {}).get("external-id", [])
                        if t.get("external-id-type") == "doi"
                        and t.get("external-id-relationship") in ("self", "version-of")
                    ),
                    None,
                )
                if not doi:
                    continue
                title = ((work.get("title") or {}).get("title") or {}).get("value")
                venue = (work.get("journal-title") or {}).get("value")
                kind = (
                    "preprint"
                    if ty == "preprint" or doi.startswith("10.48550/")
                    else "published"
                    if venue
                    else "other"
                )
                result = make(
                    title,
                    stamp[0],
                    venue,
                    "https://doi.org/" + doi,
                    kind,
                    evidence(
                        "orcid",
                        url,
                        author_id=code,
                        record=work.get("put-code"),
                        authorship="named_public_registry",
                        identity_source=source,
                    ),
                    end - 4,
                    end,
                    doi,
                )
                if result:
                    out[rid].append(result)
                    break
    return out, dict(log, matched_profiles=len(out))


def scholar_fields(people, client):
    """Only fields present on an author profile independently confirmed this run."""
    from urllib.parse import parse_qs, urlsplit

    from .net import soup, txt
    from .scholar import profile_id

    stats = Counter()
    for g in people.values():
        for p in g.values():
            p.pop("scholar_interests", None)
            gs = p.get("google_scholar") or {}
            check = gs.get("check") or {}
            url = check.get("source")
            if not url or check.get("status") != "verified" or not profile_id(url):
                continue
            response = client.cached_ok(url)
            if not response or profile_id(response.url) != profile_id(url):
                continue
            doc = soup(response.body)
            topics = [
                txt(el)
                for el in doc.select("#gsc_prf_int .gsc_prf_inta")
                if 2 <= len(txt(el)) <= 90
            ]
            if topics:
                p["scholar_interests"] = dict(topics=topics[:8], source=url)
                stats["interests"] += 1
            if p.get("portrait"):
                continue
            node = doc.select_one("#gsc_prf_pup-img[src]")
            src = weburl(url, node["src"]) if node else None
            if not src:
                continue
            parts = urlsplit(src)
            params = parse_qs(parts.query)
            if (
                parts.hostname == "scholar.googleusercontent.com"
                and params.get("user") == [profile_id(url)]
                and params.get("view_op") == ["view_photo"]
                and params.get("citpid")
                and name_matches(p, [node.get("alt")])
            ):
                p["portrait"] = dict(
                    url=src, source=url, method="verified_scholar_profile"
                )
                stats["portrait"] += 1
    return dict(stats)


def paper_summary(rows):
    counts = Counter(x["kind"] for x in rows)
    sources = Counter(s for x in rows for s in {q["source"] for q in x["evidence"]})
    return dict(
        total=len(rows),
        published=counts["published"],
        preprints=counts["preprint"],
        unclassified=counts["other"],
        sources=dict(sources),
        recent=[
            {k: x.get(k) for k in ("work_id", "title", "year", "url", "venue", "kind")}
            | ({"version_count": len(x["versions"])} if x.get("versions") else {})
            | {"sources": sorted({q["source"] for q in x["evidence"]})}
            for x in rows[:10]
        ],
    )


def unify(people, works, supplements):
    """Deduplicate across schools without transferring one author's proof to another."""
    from .topics import trends

    records = {rid: p for g in people.values() for rid, p in g.items()}
    data = []
    for group in works.values():
        for w in group:
            rid = w["faculty_id"]
            url = "https://dblp.org/rec/" + w["dblp_key"]
            data.append(
                (
                    rid,
                    dict(
                        w,
                        kind="published",
                        url=weburl(w.get("url")) or url,
                        doi=canonical_doi(w.get("url")),
                        proof=evidence(
                            "dblp",
                            url,
                            author_id=(records[rid].get("dblp") or {}).get("pid"),
                            authorship="verified_dblp_person",
                        ),
                    ),
                )
            )
    for extra in supplements:
        for rid in sorted(extra):
            if rid in records:
                data.extend((rid, w) for w in extra[rid])
    data = [(rid, canonicalize(dict(w))) for rid, w in data]
    leaders, skip, exact, merge_reasons = families(data)
    rank = {"published": 0, "preprint": 1, "other": 2}

    def priority(i):
        w = data[i][1]
        return (
            rank[w["kind"]],
            int(is_preprint(w) and not w["proof"].get("publisher_url")),
            int(w["proof"].get("locator") == "page"),
            SUPPLIERS.index(w["proof"]["source"]),
            w["year"],
            w.get("dblp_key", ""),
            w["url"],
        )

    best = {}
    edges = defaultdict(list)
    for i, (rid, w) in enumerate(data):
        if i in skip:
            continue
        leader = leaders[i]
        edges[rid, leader].append(i)
        if leader not in best or priority(i) < priority(best[leader]):
            best[leader] = i
    ids = {}
    for leader, i in best.items():
        w = data[i][1]
        identity = w.get("doi") or (
            w["proof"]["url"]
            if w["proof"]["source"] in ("openalex", "semantic_scholar")
            else w["url"] + "|" + norm_title(w["title"]) + "|" + str(w["year"])
        )
        ids[leader] = (
            w.get("dblp_key")
            or "work:" + hashlib.sha256(identity.encode()).hexdigest()[:40]
        )
    result = {k: [] for k in people}
    per = defaultdict(list)
    for (rid, leader), indices in edges.items():
        uid = ids[leader]
        chosen = data[min(indices, key=priority)][1]
        evidence_rows = []
        versions = {}
        for i in sorted(indices, key=priority):
            w = data[i][1]
            proof = dict(w["proof"], reported_year=w["year"], reported_kind=w["kind"])
            locator = w.get("doi") or w.get("dblp_key") or w["url"]
            versions.setdefault(
                (locator, w["year"], w["kind"]),
                {
                    k: w.get(k)
                    for k in (
                        "title",
                        "year",
                        "doi",
                        "dblp_key",
                        "venue",
                        "url",
                        "kind",
                    )
                },
            )
            if w.get("doi"):
                proof["reported_doi"] = w["doi"]
            if w.get("dblp_key"):
                proof["dblp_key"] = w["dblp_key"]
            if w["title"] != chosen["title"]:
                proof["reported_title"] = w["title"]
            if w["url"] != chosen["url"]:
                proof["record_url"] = w["url"]
            if proof not in evidence_rows:
                evidence_rows.append(proof)
        row = {
            k: v
            for k, v in chosen.items()
            if k not in ("proof", "faculty_id", "byline") and not k.startswith("_")
        }
        row.update(faculty_id=rid, work_id=uid, evidence=evidence_rows)
        if len(versions) > 1:
            row["versions"] = list(versions.values())
            row["merge_reasons"] = sorted(merge_reasons.get(leader, ()))
        if is_preprint({"url": row["url"]}):
            row["linked_version"] = "preprint"
        if any(e.get("locator") == "page" for e in evidence_rows) and row["url"] in {
            e.get("url") for e in evidence_rows
        }:
            row["linked_version"] = "bibliography"
        per[rid].append(row)
    total_edges = 0
    for rid, p in records.items():
        rows = sorted(
            per[rid],
            key=lambda w: (
                -w["year"],
                rank[w["kind"]],
                w["title"].casefold(),
                w["work_id"],
            ),
        )
        if len({w["work_id"] for w in rows}) != len(rows):
            raise ValueError("Nonunique publication key for " + rid)
        p["paper_evidence"] = paper_summary(rows)
        p["recent_topic_evidence"] = trends(rows)
        result[p["school_key"]].extend(rows)
        total_edges += len(rows)
    return result, dict(
        input_rows=len(data),
        associations=total_edges,
        distinct_works=len(set(ids.values())),
        consolidated_rows=len(data) - total_edges - len(skip),
        excluded_rows=len(skip),
        diagnostics=dict(exact),
    )


def refresh(people, works, refs, rosters, client, day, workers, *, use_apis=True):
    from .citation_sources import collect_ids
    from .first_party import collect

    rows = {rid: p for g in people.values() for rid, p in g.items()}
    out = {}
    more = []
    if use_apis:
        from .identity import resolve_gaps
        from .paper_recovery import recovery_candidates, verify_split_articles

        ids = collect_ids(people, refs, rosters, client)
        skip = {w["faculty_id"] for school in works.values() for w in school} | {
            rid
            for rid, p in rows.items()
            if p.get("citation_metrics", {}).get("openalex", {}).get("status")
            == "verified"
        }
        out["employment"] = resolve_gaps(rows, ids, client, skip)
        from .attribution import expanded_search

        out["expanded_authors"] = expanded_search(rows, ids, client, day)
        out["secondary_search"] = recovery_candidates(rows, ids, skip, client, day)
        oa, out["openalex"] = openalex_works(rows, client, day)
        more.append(oa)
        s2, out["semantic_scholar"] = semantic_works(rows, client, day)
        more.append(s2)
        registry, out["orcid"] = registry_works(rows, ids, client, day)
        more.append(registry)
    linked = {}
    home, out["homepage"] = collect(people, client, day, workers, linked=linked)
    more.append(home)
    if use_apis:
        from .attribution import assess, recover_candidates
        from .registry_works import expand

        out["secondary_dblp"] = expand(rows, refs, works, ids, client, day, more[1:])

        out["candidate_attribution"] = recover_candidates(
            rows, oa, works, more[1:], client, ids, day
        )
        verify_split_articles(rows, oa, works, client)
        out["identity_audit"] = screen_authorships(rows, oa, works, more[1:])
        from .paper_recovery import resolve_dois

        covered = {w["faculty_id"] for g in works.values() for w in g} | {
            i
            for g in more
            for i, items in g.items()
            if any(w["kind"] == "published" for w in items)
        }
        extra, out["page_doi"] = resolve_dois(rows, client, day, linked, covered)
        more.append(extra)
        from .crossref import recover

        covered.update(
            i
            for i, items in extra.items()
            if any(w["kind"] == "published" for w in items)
        )
        cross, out["crossref"] = recover(rows, ids, client, day, covered)
        more.append(cross)
        info = out["openalex"]["check"]
        out["attribution"] = assess(
            rows,
            oa,
            works,
            more[1:],
            complete=not any(
                info.get(k)
                for k in (
                    "incomplete_batches",
                    "failed_pages",
                    "http_429",
                    "free_budget_guard",
                )
            ),
        )
    unified, out["merge"] = unify(people, works, more)
    return unified, out


def screen_authorships(rows, oa, works, other):
    """Anchor papers in a byline affiliation, a first-party work or repeated collaboration.
    Never expand through a chain of inferred papers. Suppress suspect author totals.
    """
    from .citation_sources import INSTITUTION_IDS

    anchors = defaultdict(list)
    for school in works.values():
        for w in school:
            anchors[w["faculty_id"]].append(w)
    for provider in other:
        for rid, values in provider.items():
            anchors[rid].extend(
                w for w in values if w["proof"]["source"] in ("homepage", "orcid")
            )
    stats = Counter()
    for rid, items in oa.items():
        p = rows[rid]
        # Repeated pages, a merged OpenAlex profile and the solo fallback must
        # not create a second vote for the same paper or collaborator.
        unique = {}
        for item in items:
            name = item["proof"]["url"]
            if name not in unique:
                unique[name] = item
            elif unique[name]["proof"]["author_id"] != item["proof"]["author_id"]:
                unique[name]["proof"]["competing_ids"] = True
        stats["repeated_work_hits"] += len(items) - len(unique)
        items = list(unique.values())
        target = INSTITUTION_IDS.get(p["school_key"])
        confirmed = defaultdict(set)
        for w in anchors[rid]:
            if len(norm_title(w["title"])) >= 18:
                confirmed[norm_title(w["title"])].add(w["year"])
        doi_set = {
            v
            for w in anchors[rid]
            if (v := canonical_doi(w.get("doi") or w.get("url")))
        }
        peers = Counter()
        places = Counter()
        seed = {}
        for i, w in enumerate(items):
            affiliations = w.get("_institutions", [])
            places.update(set(affiliations))
            strong = w.pop("_extra_anchor", None)
            if strong and not w["proof"].get("competing_ids"):
                seed[i] = strong
            elif w.get("doi") and w["doi"] in doi_set:
                seed[i] = "corroborated_doi"
            elif any(
                abs(y - w["year"]) <= 1
                for y in confirmed.get(norm_title(w["title"]), ())
            ):
                seed[i] = "corroborated_title"
            elif (
                target
                and target in affiliations
                and not w["proof"].get("competing_ids")
                and not w["proof"].get("candidate_only")
            ):
                seed[i] = "byline_institution"
            elif (
                w["proof"].get("candidate_only")
                and not w["proof"].get("competing_ids")
                and target in affiliations
                and name_matches(p, [w["proof"].get("author")])
                and len(p["refresh"].get("openalex_work_candidates", {})) == 1
                and p.get("refresh", {}).get("bibliographic_name", {}).get("orcid")
            ):
                # A single split candidate still must have the correct
                # affiliation on this work and full byline, not just initials.
                seed[i] = "split_byline_and_institution"
            if i in seed and len(w.get("_peers", [])) <= 40:
                peers.update(set(w.get("_peers", [])))
        selected = []
        removed = []
        unsupported = 0
        for i, w in enumerate(items):
            coauthors = w.pop("_peers", [])
            institutions = w.pop("_institutions", [])
            support = seed.get(i)
            previous = {a for a in coauthors if peers[a]}
            if (
                not support
                and not w["proof"].get("competing_ids")
                and not w["proof"].get("candidate_only")
                and len(coauthors) <= 40
                and (len(previous) >= 2 or any(peers[a] >= 2 for a in previous))
            ):
                support = "recurring_coauthors"
                w["proof"]["linked_coauthors"] = sorted(previous)[:3]
            if support:
                w["proof"]["corroboration"] = support
                if institutions:
                    w["proof"]["institutions"] = institutions
                stats[support] += 1
                selected.append(w)
            else:
                unsupported += int(bool(institutions))
                removed.append(w["proof"]["url"])
        oa[rid] = selected
        stats["withheld_works"] += len(removed)
        if removed:
            p["refresh"]["works_for_review"] = dict(
                count=len(removed), examples=removed[:4]
            )
        elif "works_for_review" in p["refresh"]:
            p["refresh"].pop("works_for_review")
        # Many unrelated employers and many disconnected works warrant
        # withholding the entire provider total, not just the suspect items.
        if p.get("citation_metrics", {}).get("openalex", {}).get(
            "status"
        ) == "verified" and (
            (len(places) >= 6 and unsupported >= 6 and unsupported >= 0.25 * len(items))
            or (not seed and len(places) >= 4 and unsupported >= 4)
        ):
            metric = p["citation_metrics"]["openalex"]
            p.setdefault("citation_review", []).append(
                dict(
                    reason="disconnected_authorships",
                    candidate=metric,
                    employers=len(places),
                    without_link=unsupported,
                    total_works=len(items),
                )
            )
            p["citation_metrics"]["openalex"] = dict(
                status="disconnected_authorships", total_citations=None
            )
            stats["withheld_profiles"] += 1
    for rid, p in rows.items():
        m = p.get("citation_metrics", {}).get("openalex", {})
        if m.get("status") != "verified":
            continue
        proof = m.get("evidence", {})
        h = proof.get("affiliation_history") or {}
        if not h:
            continue
        span = h["last"] - h["first"]
        # A long career or a large collaboration by itself isn't evidence
        # of a merge. Escalate combinations of independent warning signs.
        anomaly = (
            span >= 55 and h["institutions"] >= 12 and h["years_at_school"] * 3 < span
        )
        single_old = (
            proof.get("method") == "name_and_affiliation"
            and h["years_at_school"] == 1
            and h["max_in_one_year"] >= 3
            and not oa.get(rid)
            and not anchors.get(rid)
        )
        if anomaly or single_old:
            reason = (
                "fragmented_affiliation_history" if anomaly else "isolated_affiliation"
            )
            p.setdefault("citation_review", []).append(dict(reason=reason, candidate=m))
            p["citation_metrics"]["openalex"] = dict(
                status=reason, total_citations=None
            )
            stats[reason] += 1
            stats["withheld_profiles"] += 1
    stats["matched_after_screening"] = sum(bool(v) for v in oa.values())
    return dict(stats)
