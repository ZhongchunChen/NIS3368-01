"""Secondary work-level checks for previously unfilled faculty records."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from urllib.parse import unquote, urlsplit

from .alumni import text
from .citation_sources import INSTITUTION_IDS, Source, chunks, name_matches
from .identity import strict_byline
from .net import clean, weburl
from .publications import ARXIV, canonical_doi, evidence, make, oa_work


def doi_link(target):
    url = weburl(target)
    if not url:
        return
    parsed = urlsplit(url)
    host = parsed.hostname.removeprefix("www.")
    path = unquote(parsed.path)
    if host in ("doi.org", "dx.doi.org"):
        return canonical_doi(path.lstrip("/"))
    if host in ("arxiv.org", "export.arxiv.org"):
        match = ARXIV.search(url)
        if match:
            return "10.48550/arxiv." + match[1]
    if host in (
        "dl.acm.org",
        "link.springer.com",
        "onlinelibrary.wiley.com",
        "direct.mit.edu",
        "journals.sagepub.com",
        "pubs.acs.org",
    ):
        m = re.search(r"/(10\.\d{4,9}/\S+)", path)
        if m:
            return canonical_doi(m[1])
    if host == "aclanthology.org" and re.fullmatch(
        r"/\d{4}\.[A-Za-z0-9-]+\.\d+(?:\.pdf|/)?", path
    ):
        return "10.18653/v1/" + path.strip("/").removesuffix(".pdf").lower()


def references(doc, url, p, kind):
    from .first_party import owner_pattern

    pattern = owner_pattern(p)
    if not pattern:
        return
    for a in doc.xpath("//a[@href]"):
        target = weburl(url, a.get("href"))
        doi = doi_link(target)
        if not doi or re.search(r"[\s,|&#]", doi):
            continue
        ok = False
        for parent in list(a.iterancestors())[:4]:
            if parent.tag in ("nav", "header", "main", "body", "section", "html"):
                break
            q = text(parent)
            if len(q) > 1200:
                break
            if pattern.search(q) and not parent.xpath(".//li[2]"):
                ok = True
                break
        if ok or kind == "works":
            yield doi, dict(source=url, href=target, byline=ok)


def embedded(p, doc, url, day):
    """Cite only BibTeX or JSON-LD entries with a complete byline and stable identifier."""
    end = int(day[:4])
    for e in doc.xpath("//script[@type='application/ld+json']"):
        try:
            records = json.loads(e.text or "")
        except (ValueError, TypeError):
            continue
        if isinstance(records, dict):
            records = records.get("@graph") or [records]
        if not isinstance(records, list):
            continue
        for rec in records:
            if not isinstance(rec, dict) or rec.get("@type") not in (
                "ScholarlyArticle",
                "MedicalScholarlyArticle",
            ):
                continue
            authors = rec.get("author") or []
            if not isinstance(authors, list):
                authors = [authors]
            byline = [a.get("name") if isinstance(a, dict) else a for a in authors]
            if not name_matches(p, byline):
                continue
            doi = canonical_doi(rec.get("url")) or canonical_doi(rec.get("identifier"))
            stamp = str(rec.get("datePublished") or "")
            if not doi or stamp[:10] > day:
                continue
            row = make(
                rec.get("headline") or rec.get("name"),
                stamp[:4],
                "",
                "https://doi.org/" + doi,
                "other",
                evidence(
                    "homepage", url, authorship="structured_article", author=p["name"]
                ),
                end - 4,
                end,
                doi,
            )
            if row:
                yield row
    for node in doc.xpath("//pre|//code|//textarea|//script[@type='text/x-bibtex']"):
        raw = node.text_content()
        if not raw or len(raw) > 500000:
            continue
        for raw_item in re.split(r"(?m)(?=^\s*@\w+\s*\{)", raw):
            if not re.match(
                r"\s*@(article|inproceedings|misc|unpublished)\s*\{", raw_item, re.I
            ):
                continue
            fields = {
                k.lower(): clean(v.replace("{", "").replace("}", ""))
                for k, v in re.findall(
                    r'(?mi)^\s*(title|year|author|doi|url|journal|booktitle)\s*=\s*["{]?(.+?)["}]?\s*,?\s*$',
                    raw_item,
                )
            }
            if not name_matches(
                p, re.split(r"\s+and\s+", fields.get("author", ""), flags=re.I)
            ):
                continue
            doi = canonical_doi(fields.get("doi")) or doi_link(fields.get("url"))
            if not doi:
                continue
            venue = fields.get("booktitle") or fields.get("journal") or ""
            kind = (
                "preprint"
                if doi.startswith("10.48550/")
                else "published"
                if venue and re.match(r"\s*@(article|inproceedings)", raw_item, re.I)
                else "other"
            )
            row = make(
                fields.get("title"),
                fields.get("year"),
                venue,
                "https://doi.org/" + doi,
                kind,
                evidence(
                    "homepage", url, authorship="structured_bibtex", author=p["name"]
                ),
                end - 4,
                end,
                doi,
            )
            if row:
                yield row


def resolve_dois(records, client, day, refs, already):
    """A DOI on a page does not imply authorship. Check the exact DOI and byline."""
    todo = defaultdict(dict)
    for rid, links in refs.items():
        if rid in already:
            continue
        for doi, meta in sorted(links.items(), key=lambda kv: not kv[1]["byline"])[:24]:
            if canonical_doi(doi) and not re.search(r"[,|&\s]", doi):
                todo[doi][rid] = meta
    found = defaultdict(list)
    api = Source("openalex", client)
    count = Counter()
    try:
        for batch in chunks(sorted(todo), 30):
            response = api.call(
                "works",
                dict(
                    filter="doi:" + "|".join(batch),
                    per_page=100,
                    select="id,title,publication_year,publication_date,type,doi,authorships,primary_location,is_retracted",
                ),
            )
            if not response or not isinstance(response, dict):
                continue
            for entry in response.get("results", []):
                doi = canonical_doi(entry.get("doi"))
                if doi not in batch:
                    continue
                for rid, ref in todo[doi].items():
                    p = records[rid]
                    hits = []
                    for a in entry.get("authorships", []):
                        by = a.get("raw_author_name") or (a.get("author") or {}).get(
                            "display_name"
                        )
                        if not strict_byline(p, by):
                            continue
                        if not name_matches(p, [by]) and not ref["byline"]:
                            continue
                        uid = ((a.get("author") or {}).get("id") or "").split("/")[-1]
                        if not re.fullmatch("A[0-9]+", uid):
                            continue
                        hits.append(uid)
                    if len(hits) != 1:
                        continue
                    year = int(day[:4])
                    w = oa_work(entry, hits[0], p, year - 4, year, day)
                    if not w:
                        continue
                    if (
                        not ref["byline"]
                        and INSTITUTION_IDS.get(p["school_key"])
                        not in w["_institutions"]
                    ):
                        continue
                    w["proof"].update(
                        corroboration="personal_page_doi_and_byline",
                        faculty_url=ref["source"],
                        linked_from=ref["href"],
                    )
                    w.pop("_institutions", None)
                    w.pop("_peers", None)
                    found[rid].append(w)
                    count["links"] += 1
    finally:
        api.session.close()
    return found, dict(
        doi_candidates=len(todo),
        matched_profiles=len(found),
        calls=dict(api.calls),
        stop=api.stop,
        **count,
    )


def recovery_candidates(rows, ids, covered, client, day):
    """Look up remaining researchers after the main join. No totals from this path."""
    from .citation_sources import author_values, institution_match, orcid
    from .identity import variants

    queries = defaultdict(lambda: defaultdict(list))
    by_code = defaultdict(list)
    possible = defaultdict(dict)
    fields = (
        "id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations"
    )
    year = int(day[:4])
    log = Counter()
    for rid, p in rows.items():
        if rid in covered or not p["refresh"].get("official_directory_seen"):
            continue
        metric = p.get("citation_metrics", {}).get("openalex", {})
        if metric.get("status") in (
            "shared_author_id",
            "verified",
            "conflicting_paper_identity",
        ):
            continue
        codes = ids[rid].get("orcid", {})
        if len(codes) > 1:
            continue
        if codes:
            by_code[next(iter(codes))].append(rid)
        if p["refresh"].get("openalex_work_candidates"):
            continue
        for n in variants(p["name"]):
            words = n.split()
            if len(words) < 2:
                continue
            # Only expand unconfirmed names. Use family names for discovery,
            # then compare the actual full name and institution on each work.
            family = words[-1].strip(".")
            if re.fullmatch(r"[A-Za-zÀ-ž'-]{3,40}", family):
                queries[p["school_key"]][family].append(rid)
    api = Source("openalex", client)
    api.budget = 0.085

    def examine(val, rid, by_orcid=False):
        p = rows[rid]
        v = author_values(p, "openalex", val)
        if not v:
            return
        code = orcid(val.get("orcid"))
        expect = ids[rid].get("orcid", {})
        if code and expect and code not in expect:
            return
        inst = institution_match(p, val, year)
        if not inst and not (by_orcid and code in expect):
            return
        possible[rid][v["author_id"]] = (
            "confirmed_employment_orcid"
            if by_orcid and code in expect and p["refresh"].get("orcid_employment")
            else "secondary_name_and_employer"
        )

    try:
        for batch in chunks(sorted(by_code), 30):
            response = api.call(
                "authors",
                dict(filter="orcid:" + "|".join(batch), select=fields, per_page=100),
            )
            if not response:
                continue
            for a in response.get("results", []):
                oc = orcid(a.get("orcid"))
                if oc in batch and len(by_code[oc]) == 1:
                    examine(a, by_code[oc][0], True)
        for k, names in sorted(queries.items()):
            if k not in INSTITUTION_IDS:
                continue
            for group in chunks(sorted(names), 9):
                f = (
                    "affiliations.institution.id:"
                    + INSTITUTION_IDS[k]
                    + ",display_name:"
                    + "|".join(group)
                )
                resp = api.call("authors", dict(filter=f, select=fields, per_page=200))
                if not resp:
                    continue
                vals = resp.get("results", [])
                if len(vals) < resp.get("meta", {}).get("count", 0):
                    log["partial_family_query"] += 1
                for rid in {rid for family in group for rid in names[family]}:
                    for a in vals:
                        examine(a, rid)
    finally:
        api.session.close()
    for i, suggested in sorted(possible.items()):
        if not suggested:
            continue
        bucket = rows[i]["refresh"].setdefault("openalex_work_candidates", {})
        for uid, source in suggested.items():
            if source == "confirmed_employment_orcid" or uid not in bucket:
                bucket[uid] = source
        log["expanded_profiles"] += 1
    return dict(calls=dict(api.calls), stop=api.stop, **log)


def verify_split_articles(rows, oa, works, client):
    """Only permit per-work matches. A second unverified candidate cannot be its own witness."""
    from .alumni import tree
    from .first_party import targets
    from .publications import norm_title

    index = defaultdict(set)
    for school, group in works.items():
        for w in group:
            if len(norm_title(w["title"])) < 25:
                continue
            index[school, norm_title(w["title"]), w["year"]].add(w["faculty_id"])
    authors = {
        x["author_id"]: i
        for i, p in rows.items()
        if (x := p.get("citation_metrics", {}).get("openalex", {})).get("status")
        == "verified"
    }
    for rid, items in oa.items():
        candidates = [w for w in items if w["proof"].get("candidate_only")]
        if not candidates:
            continue
        p = rows[rid]
        loc = p["school_key"]
        institution = INSTITUTION_IDS.get(loc)
        sources = {}
        for url in p.get("refresh", {}).get("named_profile_pages", [])[:5]:
            reply = client.cached_ok(url)
            if not reply:
                continue
            doc = tree(reply.body, keep_navigation=True)
            if doc is None:
                continue
            sources[reply.url] = norm_title(text(doc))
            for target, kind in targets(doc, reply.url):
                if kind != "works":
                    continue
                linked = client.cached_ok(target)
                if not linked:
                    continue
                from .alumni import within_site

                if not within_site(reply.url, linked.url):
                    continue
                sub = tree(linked.body)
                if sub is not None:
                    sources[linked.url] = norm_title(text(sub))
        for w in candidates:
            if not name_matches(p, [w["proof"].get("author")]):
                continue
            t = norm_title(w["title"])
            if len(t) < 25:
                continue
            doc = next((u for u, content in sources.items() if t in content), None)
            if doc:
                w["_extra_anchor"] = "named_page_full_title"
                w["proof"]["faculty_url"] = doc
                continue
            if institution not in w["_institutions"]:
                continue
            co = {authors[uid] for uid in w["_peers"] if uid in authors}
            same = co & index.get((loc, t, w["year"]), set())
            if same and len(w["_peers"]) <= 24:
                w["_extra_anchor"] = "institution_and_dblp_coauthor"
                w["proof"]["verified_coauthor_ids"] = sorted(same)
                continue
            method = (p["refresh"].get("openalex_work_candidates") or {}).get(
                w["proof"]["author_id"]
            )
            if method == "confirmed_employment_orcid":
                w["_extra_anchor"] = "employment_orcid_and_byline"
                w["proof"]["orcid_source"] = p["refresh"]["orcid_employment"]["source"]


def author_year_list(p, doc, url, day):
    """Parse structured author–year citations on a dedicated personal publication page.

    Keep the faculty page as the locator when there is no article URL. The
    title must be an independent DOM element between a named byline and a
    venue. Never treat an entire list, a CV heading or a coauthor as a title.
    """
    from .alumni import key
    from .evidence import names_for
    from .first_party import NON_TITLE, owner_pattern
    from .publications import acceptable, norm_title

    end = int(day[:4])
    pattern = owner_pattern(p)
    if pattern is None:
        return
    titles = [text(n) for n in doc.xpath("//title|//h1") if len(text(n)) < 170]
    aliases = set()
    for header in titles:
        if not any(key(n) in key(header) for n in names_for(p) if n):
            continue
        for part in re.findall(r"\(([^()]{4,60})\)", header):
            terms = part.split()
            if len(terms) >= 2 and all(
                re.fullmatch(r"[A-Z][\w'’.-]*", t) for t in terms
            ):
                if (
                    len(
                        set(key(v) for v in terms if len(key(v)) > 1)
                        & set(key(v) for v in p["name"].split())
                    )
                    >= 2
                ):
                    aliases.add(part)
    for node in doc.xpath("//li[not(.//li)]|//p[not(ancestor::li)]|//tr[not(.//tr)]"):
        content = text(node)
        if not 45 < len(content) < 880 or re.search(
            r"\b(?:submitted|under review|forthcoming|to appear|accepted for|in preparation|retracted|withdrawn)\b",
            content,
            re.I,
        ):
            continue
        m = re.fullmatch(
            r"(?P<authors>.{4,430}?)\s*\((?P<year>20\d{2})[a-z]?\)\s*[.,:]\s*(?P<rest>.+)",
            content,
        )
        if not m or not end - 4 <= int(m["year"]) <= end:
            continue
        authors = m["authors"]
        if re.search(r"\b(?:19|20)\d\d\b|https?://|[;:]", authors):
            continue
        byline = pattern.search(authors)
        owner = (
            byline[0]
            if byline
            else next((s for s in sorted(aliases) if s in authors), None)
        )
        if not owner:
            continue
        rest = m["rest"].strip(' "“')
        names = [
            text(t).strip(' ."“”')
            for t in node.xpath(".//b|.//strong|.//span[@class='title']|.//a[@href]")
        ]
        title = next(
            (
                s
                for s in names
                if rest.startswith(s)
                and acceptable(s)
                and len(norm_title(s)) >= 14
                and not NON_TITLE.search(s)
            ),
            None,
        )
        if not title or len(title.split()) < 3 or pattern.search(title):
            continue
        tail = rest[len(title) :].strip(' .,"”')
        if len(tail) < 4 or len(tail) > 330:
            continue
        if re.search(
            r"\b(?:encyclopedia|book chapter|invited talk|technical report|edited volume|slides|abstract book|tutorial|workshop proposal)\b",
            tail,
            re.I,
        ):
            continue
        if re.search(r"\b(?:arxiv|preprint|biorxiv)\b", tail, re.I):
            kind = "preprint"
        elif re.search(
            r"\b(?:journal|transactions|proceedings|conference|symposium|workshop|IEEE|ACM|letters|review|nature|science)\b",
            tail,
            re.I,
        ):
            kind = "published"
        else:
            continue
        dest = next(
            (
                u
                for a in node.xpath(".//a[@href]")
                if (u := weburl(url, a.get("href")))
                and (doi_link(u) or norm_title(text(a)) == norm_title(title))
            ),
            url,
        )
        entry = make(
            title,
            m["year"],
            tail[:215],
            dest,
            kind,
            evidence(
                "homepage",
                url,
                authorship="personal_author_year_list",
                author=owner,
                excerpt=content[:700],
                locator="page" if dest == url else "article",
            ),
            end - 4,
            end,
            doi_link(dest),
        )
        if entry:
            yield entry


def marked_bibliography(p, doc, url, day, standalone=False):
    """Read a complete citation without assuming that every link is a publication."""
    from .first_party import NON_TITLE, PAPER_PATH, VENUE, owner_pattern
    from .publications import acceptable, norm_title

    pattern = owner_pattern(p)
    if not pattern:
        return
    end = int(day[:4])
    scope = re.compile(
        r"^(?:(?:selected|recent|featured|refereed|conference|journal|peer.reviewed|key|all|research|major)\s+)*(?:publications?|papers?|articles?|conference proceedings|journal articles|books and papers|preprints?)(?:\s*[:\(\d\)–-]+)?$",
        re.I,
    )
    if not standalone:
        sections = [
            n
            for n in doc.xpath("//h1|//h2|//h3|//h4|//h5|//strong")
            if scope.fullmatch(text(n))
        ]
        if not sections:
            return
    entries = doc.xpath(
        "//li[not(.//li)]|//article[not(.//article)]|//div[@class='publication' or @class='pub' or @class='paper' or @class='citation']|//tr[not(.//tr)]|//p[not(ancestor::li)]"
    )
    seen = set()
    for item in entries:
        t = text(item)
        if not 48 <= len(t) <= 780 or not pattern.search(t):
            continue
        if re.search(
            r"\b(?:patents?|news|talks?|dissertation|thesis|received (?:the|a)|course|teaching|keynote|in preparation|withdrawn|under review|upcoming|to appear|submitted|slides only|abstract only|best paper award|workshop proposal)\b",
            t,
            re.I,
        ):
            continue
        if not standalone:
            h = item.xpath(
                "preceding::*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5][1]"
            )
            if not h or not scope.fullmatch(text(h[0])):
                continue
        yrs = set(re.findall(r"(?<![\d.])((?:19|20)\d{2})(?!\d)", t))
        if len(yrs) != 1:
            continue
        y = int(next(iter(yrs)))
        if not end - 4 <= y <= end:
            continue
        venue = VENUE.search(t)
        if not venue or venue[0].lower() == "www":
            continue
        # A bold author or venue isn't a title. Prefer explicit title markup.
        title_nodes = item.xpath(
            ".//*[@itemprop='headline' or @class='papertitle' or @class='paper-title' or @class='title' or @class='publication-title']|.//papertitle|.//cite|.//h3|.//h4|.//strong|.//b|.//a[@href]"
        )
        choices = [text(x) for x in title_nodes] + re.findall(
            r'["“]([^"”]{18,230})["”](?:[.,]|\s+In\b)', t
        )
        valid = {}
        for v in choices:
            title = v.strip(' []“”".')
            if (
                len(title.split()) < 4
                or not 20 <= len(title) <= 235
                or not acceptable(title)
                or pattern.search(title)
            ):
                continue
            if (
                YEAR_LABEL.search(title)
                or NON_TITLE.search(title)
                or VENUE.match(title)
            ):
                continue
            if len(title.split(",")) > 3 or re.search(
                r"(?i)\b(?:PDF|code and data|project page|more info|full text|view article|google scholar|download|conference|extended version|read more|video|journal of|doi)\b",
                title,
            ):
                continue
            if not pattern.search(t.replace(title, "")) or not VENUE.search(
                t.replace(title, "")
            ):
                continue
            if len(title.split()) <= 6 and all(c[:1].isupper() for c in title.split()):
                continue
            valid[norm_title(title)] = title
        if len(valid) != 1:
            continue
        label, title = next(iter(valid.items()))
        if (label, y) in seen:
            continue
        # Direct URLs are handled by the regular publication parser.
        links = [weburl(url, a.get("href")) for a in item.xpath(".//a[@href]")]
        if any(u and PAPER_PATH.search(u) for u in links):
            continue
        if re.search(r"\b(?:arxiv|preprint)\b", t, re.I):
            continue
        row = make(
            title,
            y,
            venue[0],
            url,
            "published",
            evidence(
                "homepage",
                url,
                authorship="named_bibliography",
                author=pattern.search(t)[0],
                excerpt=t,
                locator="page",
            ),
            end - 4,
            end,
        )
        if row:
            seen.add((label, y))
            yield row


YEAR_LABEL = re.compile(
    r"(?:\b20\d{2}\s*$|\b(?:oral|demo|highlight|spotlight|best paper|awards?|nominee|nominated)\b)",
    re.I,
)
