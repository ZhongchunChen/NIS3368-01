"""Follow a bounded number of personal-site links. Preserve quotations for review."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from lxml import etree, html

from .alumni import person_url, text, within_site
from .evidence import Profile, names_for, parse_notices
from .net import clean, weburl
from .publications import ARXIV, acceptable, canonical_doi, evidence, make, norm_title

PAPER_LINK = re.compile(
    r"(?:(?:all|full|recent|selected|my|more|other|research|peer.reviewed|list of|full list of) )*(?:papers|publications?|pubs|articles|bibliography)(?: list| and preprints| by year)?",
    re.I,
)
JOIN_LINK = re.compile(
    r"(?:(?:for|information for|advice for|to) )?(?:join(?:ing)? (?:us|(?:the |my |our )?(?:group|lab))|(?:prospective|potential|interested|visiting|future|new) (?:Ph\.?D\.? |graduate |research )?(?:students?|applicants?|interns?)|(?:research |ph\.?d\.? |open |student )?(?:positions?|opportunities|openings|internships?)|apply|join|recruiting|recruitment|working with me|work with (?:me|us)|hiring|advising|interns|visitors)",
    re.I,
)


def targets(doc, base):
    found = defaultdict(dict)
    for a in doc.xpath("//a[@href]"):
        label = clean(text(a) or a.get("title")).strip("→»↗: ▸+.")
        if not label or len(label) > 65:
            continue
        kind = (
            "works"
            if PAPER_LINK.fullmatch(label)
            else "join"
            if JOIN_LINK.fullmatch(label)
            else ""
        )
        if not kind:
            path = a.get("href", "").split("?", 1)[0].strip("/").split("/")[-1]
            if re.fullmatch(
                r"(?:pubs|publications?|papers|selected[-_]publications)(?:\.html?)?",
                path,
                re.I,
            ):
                kind = "works"
            elif re.fullmatch(
                r"(?:join[-_]?us|prospective[-_]?students?|openings|positions|recruit(?:ing|ment)?|apply|join|advising|internships?)(?:\.html?)?",
                path,
                re.I,
            ):
                kind = "join"
            elif re.fullmatch(
                r"(?:[Ii]nformation |[Aa]dvice )?(?:for )?(?:working with (?:us|me)|join(?:ing)? (?:our|the|my) (?:team|lab|group)|interested in joining|prospective students? (?:and|&) postdocs?|apply to join|frequently asked questions for applicants|student opportunities|open positions|for students|interested students|new students|prospective ph\.?d\.?s?)\??",
                label,
                re.I,
            ):
                kind = "join"
        if not kind:
            continue
        target = person_url(weburl(base, a.get("href")))
        if (
            not target
            or target.rstrip("/") == base.rstrip("/")
            or not within_site(base, target)
        ):
            continue
        if re.search(
            r"logout|signout|action=|[.](?:bib|txt|doc|tex|zip|rss|xml)$", target, re.I
        ):
            continue
        found[kind].setdefault(target, label)
    return [(u, kind) for kind in ("works", "join") for u in list(found[kind])[:2]]


def document(reply):
    if not reply.ok or not reply.body.lstrip().removeprefix(
        b"\xef\xbb\xbf"
    ).lstrip().startswith(b"<"):
        return
    try:
        return html.fromstring(
            reply.body, parser=html.HTMLParser(encoding="utf-8", recover=True)
        )
    except (etree.ParserError, ValueError):
        return


def visit(p, client, process=None):
    seen = set()
    counts = Counter()
    links = {}
    for u, attempt in p.get("refresh", {}).get("source_attempts", {}).items():
        if attempt.get("result") != "read" or not attempt.get("identity_confirmed"):
            continue
        reply = client.get(u)
        if reply.url in seen:
            continue
        doc = document(reply)
        if doc is None:
            continue
        seen.add(reply.url)
        for target, kind in targets(doc, reply.url):
            links[target] = (reply.url, kind)
        counts["profiles"] += 1
        if process:
            process(p, doc, reply.url, "main")
    # Follow a laboratory's own intake page only after a first-person
    # relationship or a named PI was confirmed. Do not adopt group-wide
    # paper lists or openings as this professor's personal offer.
    group = p.get("group", {})
    source = (group.get("links") or {}).get("lab")
    claim = (group.get("verified_link_evidence") or {}).get("lab") or {}
    if source and source not in seen and claim and hasattr(client, "cached_ok"):
        lab = client.cached_ok(source)
        if lab and within_site(source, lab.url):
            doc = document(lab)
            if doc is not None:
                for target, kind in targets(doc, lab.url):
                    if kind == "join":
                        links.setdefault(target, (lab.url, "lab_join"))
                if process:
                    process(p, doc, lab.url, "lab_join")
    for target, (base, kind) in links.items():
        if target in seen or counts[kind + "_attempts"] >= 2:
            continue
        counts[kind + "_attempts"] += 1
        reply = client.get(target)
        if reply.url in seen or not within_site(base, reply.url):
            continue
        doc = document(reply)
        if doc is None:
            continue
        seen.add(reply.url)
        counts[kind + "_pages"] += 1
        if process:
            process(p, doc, reply.url, kind)
    return counts


def run(people, client, workers=16, process=None):
    stats = Counter()
    records = [p for g in people.values() for p in g.values()]
    with ThreadPoolExecutor(min(24, workers)) as pool:
        for n, counts in enumerate(
            pool.map(lambda p: visit(p, client, process), records), 1
        ):
            stats.update(counts)
            if n % 500 == 0:
                print("personal sites", n, dict(stats), flush=True)
    return dict(stats)


YEAR = re.compile(r"(?<!\d)(20[1-3]\d)(?!\d)")
PAPER_PATH = re.compile(
    r"(?:doi\.org/10\.|arxiv\.org/(?:abs|pdf)/|\.pdf(?:\?|$)|openreview\.net/(?:forum|pdf)|aclanthology\.org/|proceedings\.|ieeexplore\.ieee\.org/document|nature\.com/articles/|dl\.acm\.org/doi/|springer\.com/(?:article|chapter))",
    re.I,
)
VENUE = re.compile(
    r"\b(?:NeurIPS|NIPS|ICML|ICLR|ICRA|IROS|RSS|KDD|SIGMOD|VLDB|ACL|EMNLP|NAACL|COLING|CVPR|ICCV|ECCV|AAAI|IJCAI|AAAI|FAccT|SIGGRAPH|UIST|CHI|SOSP|OSDI|USENIX|NSDI|ISCA|MICRO|CCS|NDSS|S&P|POPL|PLDI|OOPSLA|ICSE|FSE|ASPLOS|STOC|FOCS|SODA|AISTATS|UAI|CoRL|TMLR|JMLR|SIGCOMM|EuroSys|WWW|WSDM|IUI|CSCW|JACM|PODS|SIGIR|WACV|ICDE|SIGMETRICS|PMLR|ICASSP|AAMAS|ACM Transactions|IEEE Transactions|Journal of|Proceedings of)\b",
    re.I,
)
NON_TITLE = re.compile(
    r"\b(?:best paper|press release|award|workshop on|submitted to|accepted (?:by|to|at)|won the|cited by|published in|click here|view paper|read more|extended abstract|download|congratulations|all publications|project website|conference on|international conference|proceedings|technical report|openreview|google scholar)\b|[<>@]|\b20\d\d\W*$",
    re.I,
)


def owner_pattern(p):
    patterns = []
    for n in names_for(p):
        parts = n.split()
        if len(parts) < 2 or len(parts[0]) < 2 or len(parts[-1]) < 2:
            continue
        first, last = re.escape(parts[0]), re.escape(parts[-1])
        patterns.extend(
            [
                first + r"\s+(?:[A-Z]\.?\s+)?" + last,
                re.escape(n),
                last + r",\s*" + first,
            ]
        )
    if patterns:
        return re.compile(r"(?<!\w)(?:" + "|".join(patterns) + r")(?!\w)", re.I)


def home_works(p, doc, url, year):
    pattern = owner_pattern(p)
    if not pattern:
        return
    seen = set()
    for a in doc.xpath("//a[@href]"):
        href = weburl(url, a.get("href"))
        if not href or href in seen or not PAPER_PATH.search(href):
            continue
        box = a
        for _ in range(5):
            box = box.getparent()
            if box is None or box.tag in (
                "body",
                "html",
                "main",
                "section",
                "ul",
                "ol",
            ):
                break
            content = text(box)
            if len(content) > 1100:
                break
            if len(content) < 45 or not pattern.search(content):
                continue
            years = set(YEAR.findall(content))
            if len(years) > 1:
                break
            if not years:
                continue
            y = int(next(iter(years)))
            if y < year - 4 or y > year:
                break
            if len(box.xpath(".//li")) > 1 or len(set(ARXIV.findall(content))) > 1:
                break
            titles = [text(a)]
            titles.extend(
                text(t)
                for t in box.xpath(
                    ".//*[@class='title' or @class='paper-title' or @class='papertitle' or @itemprop='headline']|.//papertitle|.//strong|.//b|.//h3|.//h4"
                )
            )
            # An opening quotation may be only the first clause of a longer
            # title. Require punctuation or a venue boundary after the quote.
            titles.extend(
                re.findall(
                    r'["“]([^"”]{14,220})["”](?=\s*(?:[.,;]|In\b|Proceedings\b|$))',
                    content,
                )
            )
            valid = []
            for raw in titles:
                t = raw.strip(' []"“”.*\u200b')
                if not (14 <= len(t) <= 255 and len(t.split()) >= 3 and acceptable(t)):
                    continue
                # Some publication templates bold the author, conference badge
                # or award rather than the paper title.
                if (
                    re.search(
                        r"^(?:best (?:demo|student|poster|short|paper)|IEEE MICRO Top Pick|npj digital medicine|honorable mention|distinguished paper)\b",
                        t,
                        re.I,
                    )
                    or (
                        VENUE.match(t)
                        and re.search(
                            r"\b(?:20\d\d|highlight|nominee|oral|spotlight|talk|demo|poster|top pick)\b",
                            t,
                            re.I,
                        )
                    )
                    or (
                        len(t.split()) <= 5
                        and re.search(
                            r"(?:^|,|\band)\s*"
                            + re.escape(t)
                            + r"\s*(?:,|\band\b|\(\d{4}\))",
                            content,
                        )
                    )
                    or (
                        len(t) < 26
                        and len(t.split()) <= 4
                        and not (
                            raw == text(a)
                            or t in re.findall(r'["“]([^"”]+)["”]', content)
                        )
                    )
                ):
                    continue
                if (
                    NON_TITLE.search(t)
                    or pattern.search(t)
                    or t.count(",") > 3
                    or len(t.split()) > 34
                ):
                    continue
                if t.casefold() in (
                    "full version of the paper",
                    "link to the paper",
                    "paper and supplementary material",
                ):
                    continue
                if norm_title(t) not in [norm_title(v) for v in valid]:
                    valid.append(t)
            if len(valid) != 1:
                break
            title = valid[0]
            if not pattern.search(content.replace(title, "")):
                break
            m = VENUE.search(content.replace(title, ""))
            arxiv = ARXIV.search(href)
            doi = canonical_doi(href)
            # Be conservative when a page only links an unlabelled PDF.
            kind = (
                "preprint"
                if arxiv
                else "published"
                if m
                and not re.search(
                    r"under review|submitted|preprint|to appear|workshop|arxiv",
                    content,
                    re.I,
                )
                else "other"
            )
            v = (
                m.group(0)
                if m and m.group(0).lower() not in ("journal of", "proceedings of")
                else ""
            )
            entry = make(
                title,
                y,
                v,
                href,
                kind,
                evidence(
                    "homepage",
                    url,
                    author=pattern.search(content).group(0),
                    authorship="named_byline",
                    excerpt=content[:550],
                    arxiv=arxiv[1] if arxiv else None,
                ),
                year - 4,
                year,
                doi,
            )
            if entry:
                seen.add(href)
                yield entry
            break


STUDENT = re.compile(
    r"\b(?:students?|applicants?|graduate admissions|prospective|ph\.?d\.?|interns?|internships?|visitors?|join (?:us|my|our)|work(?:ing)? with (?:me|us))\b",
    re.I,
)
VISITOR = re.compile(
    r"\b(?:visiting (?:research )?(?:students?|scholars?)|summer research|research interns?|internships?|summer interns?|interns?|visitors?)\b",
    re.I,
)
PAST = re.compile(
    r"\b(?:formerly|was an?|have been|during my|previously|completed|I worked|spent (?:a |the )?summer|past interns|joined us|former|congratulations|graduated|alumni|co.advised|won the)\b",
    re.I,
)
ME = re.compile(r"\b(?:I|we|our (?:lab|group|team)|my (?:lab|group|team)|me)\b", re.I)
NO_CONTACT = re.compile(
    r"\b(?:do not|don['’]t|please avoid|refrain from|should not|no need to|not necessary to|cannot|can['’]t|unable to|will not|won['’]t)\s+(?:please |directly |individually )?(?:e-?mail|contact|reach out|write to|(?:send|respond|reply|answer)\b(?=.{0,48}\b(?:e-?mails?|messages?|inquiries|requests?|résumés?|CVs?|applications?)\b))",
    re.I,
)
APPLY = re.compile(
    r"\b(?:fill (?:in|out)|complete (?:this|the)|use (?:this|the)|submit (?:this|the)|via (?:this|the))\b.{0,55}\b(?:form|questionnaire|survey)\b",
    re.I,
)
EMAIL = re.compile(
    r"\b(?:please |feel free to |you (?:can|may|should) |welcome to )(?:e-?mail me|contact me|send me|reach out to me|write to me)\b",
    re.I,
)
ROUTE = re.compile(
    r"\b(?:apply (?:directly |through |via |to )|(?:list|mention|indicate) (?:me|my name)|submit (?:your|an) application)\b",
    re.I,
)
OPEN = re.compile(
    r"\b(?:i|we|(?:our|my) (?:lab|group))\s*(?:['’]?(?:m|re)\b\s*)?(?:(?:am|are|is|will|can|be|always|currently|actively|also|usually|sometimes|generally|plan to|regularly|often|not|no longer|cannot|do|don['’]t|won['’]t|unable to)\s+){0,5}(?:recruit(?:ing)?|admit(?:ting)?|accept(?:ing)?|tak(?:e|ing)|host(?:ing)?|hire|hiring|look(?:ing)? for|seek(?:ing)?|welcome|have (?:no |some )?(?:openings?|positions?))\b",
    re.I,
)
NEGATIVE = re.compile(
    r"\b(?:not|never|no longer|don['’]t|won['’]t|can['’]t|cannot|unable to|no (?:openings|positions)|closed)\b",
    re.I,
)


def guidance(line, on_join=False):
    if not 22 <= len(line) <= 420 or PAST.search(line) or not STUDENT.search(line):
        return
    if re.search(
        r"\b(?:talk|conference|workshop|alumnus|my PhD|my internship|looking for (?:a |an )?(?:summer )?(?:internship|job)|as an intern|postdoctoral fellow at|hiring manager|was a student|I received|served as|my advisor)\b",
        line,
        re.I,
    ):
        return
    if not (ME.search(line) or on_join):
        return
    if re.search(r"postdoc", line, re.I) and not re.search(
        r"students?|interns?|ph\.?d\.?|visiting scholars?", line, re.I
    ):
        return
    if NO_CONTACT.search(line) or re.search(
        r"\b(?:please )?(?:avoid|stop|discourage) (?:sending |emailing|writing)|\b(?:unsolicited|cold) (?:e-?mails?|messages?).{0,45}(?:ignored|not answered|will not|won't|do not)",
        line,
        re.I,
    ):
        return "contact_restriction"
    if APPLY.search(line):
        return "application_form"
    if EMAIL.search(line) or re.search(
        r"\b(?:send (?:your |a )?(?:CV|resume|transcript)|e-?mail me (?:with|your)|reach out (?:by|via) e-?mail|contact me (?:with|by|via))\b",
        line,
        re.I,
    ):
        return "email_instructions"
    if re.search(
        r"\b(?:do not|should not|shouldn['’]t|don['’]t|cannot|can['’]t|discouraged from)\s+apply(?:ing)?\b",
        line,
        re.I,
    ):
        return "application_restriction"
    if ROUTE.search(line):
        return "application_route"
    if OPEN.search(line) and re.search(
        r"\b(?:prospective|ph\.?d|grad(?:uate)?|master.?s|intern|visitor|visiting|new student|undergraduate|doctoral|join (?:our|my))",
        line,
        re.I,
    ):
        if re.search(
            r"\b(?:I am|I['’]m) (?:currently )?(?:looking for|seeking) (?:a |an |my )?(?:postdoc|faculty|research scientist|tenure.track|new position|PhD position)",
            line,
            re.I,
        ):
            return
        return (
            "recruitment_restriction" if NEGATIVE.search(line) else "general_guidance"
        )


def collect(people, client, day, workers=16, *, linked=None):
    year = int(day[:4])
    extras = {}
    cited_titles = defaultdict(dict)

    def process(p, doc, url, kind):
        from .paper_recovery import (
            author_year_list,
            embedded,
            marked_bibliography,
            references,
        )

        if kind in ("main", "works"):
            extra = list(embedded(p, doc, url, day))
            if linked is not None:
                targets = linked.setdefault(p["id"], {})
                for doi, meta in references(doc, url, p, kind):
                    if meta["byline"] or doi not in targets:
                        targets[doi] = meta
        for elem in doc.xpath("//script|//style|//noscript|//nav|//footer|//template"):
            if elem.getparent() is not None:
                elem.drop_tree()
        rid = p["id"]
        rows, tips, dated = extras.setdefault(rid, ([], [], []))
        if kind in ("works", "main"):
            rows.extend(extra)
            rows.extend(home_works(p, doc, url, year))
            if kind == "main":
                for a in doc.xpath("//a[@href]"):
                    link = weburl(url, a.get("href"))
                    if not link or not (match := ARXIV.search(link)):
                        continue
                    title = text(a).strip(" .")
                    if (
                        20 <= len(title) <= 220
                        and acceptable(title)
                        and not NON_TITLE.search(title)
                    ):
                        cited_titles[rid][match[1]] = (title, url)
            elif cited_titles.get(rid):
                rows.extend(confirmed_title_links(p, doc, url, day, cited_titles[rid]))
            rows.extend(marked_bibliography(p, doc, url, day, kind == "works"))
            if kind == "works":
                rows.extend(author_year_list(p, doc, url, day))
        if kind == "works":
            return
        passages = []

        def record(line, mode):
            if not mode or any(line == r["quote"] for r in tips):
                return
            tips.append(
                dict(
                    category=mode,
                    quote=line,
                    source=url,
                    observed_at=day,
                    scope="lab" if kind == "lab_join" else "faculty",
                    visiting=bool(VISITOR.search(line)),
                )
            )

        for h in doc.xpath("//h1|//h2|//h3|//h4|//h5|//b|//strong"):
            title = text(h).strip(" :")
            if not re.fullmatch(
                r"(?:to |for |information for |advice (?:to|for) )?(?:prospective|potential|future|visiting|interested|new|graduate|summer) (?:ph\.?d\.? |research |graduate |doctoral |undergraduate )?(?:students?|applicants?|internships?|interns?|visitors?)(?: (?:and|&) (?:postdocs?|interns?|visitors?))?(?:.{0,8}\b20\d{2})?",
                title,
                re.I,
            ):
                continue
            block = (
                h.getparent()
                if h.getparent() is not None
                and text(h.getparent()).strip(" :") == title
                else h
            )
            nxt = block.getnext()
            if (
                nxt is None
                or nxt.tag not in ("p", "div", "ul", "ol", "blockquote")
                or nxt.xpath(".//h1|.//h2|.//h3|.//h4")
            ):
                continue
            for sentence in re.split(
                r"(?<=[!?])\s+|(?<=[a-z0-9)])\.\s+(?=[A-Z])", text(nxt)
            )[:4]:
                q = title + " — " + sentence
                record(q, guidance(q, True))
        for node in doc.xpath(
            "//p|//li[not(ul or ol)]|//div[not(div or p or ul or ol or article or section)]|//td[not(table or p)]|//blockquote[not(p)]"
        ):
            value = text(node)
            if len(value) > 1050 or not STUDENT.search(value):
                continue
            passages.append(value)
            parts = re.split(
                r"(?<=[!?])\s+|(?<=[a-z0-9)])\.\s+(?=[A-Z])",
                re.sub(r"\s+([.!?])", r"\1", value),
            )
            for line in parts:
                mode = guidance(line, kind in ("join", "lab_join"))
                record(line, mode)
        if kind == "lab_join":
            return
        # Old-style pages can put the intake term outside the paragraph,
        # or put the notice directly between line breaks. Only take the
        # sentence with the speaker and explicit date. No cross-section joins.
        visible = text(doc)
        for m in re.finditer(
            r"\b(?:I(?:['’]m)?|[Ww]e(?:['’]re)?|(?:My|Our) (?:group|lab))\s+(?=(?:am |are |will |have |do |plan |is |recruit|looking|seek|hiring|not |actively ))",
            visible,
        ):
            right = visible[m.start() : m.start() + 520]
            part = re.split(
                r"(?<=[!?\w])\s*[!?]|(?<=[a-z0-9)])\s*\.(?:\s+|$)", right, maxsplit=1
            )[0]
            if len(part) > 440 or not STUDENT.search(part):
                continue
            if YEAR.search(part) and re.search(
                r"\b(?:fall|summer|spring|winter|academic year|intake)\b", part, re.I
            ):
                passages.append(part)
        if kind != "join":
            passages = [q for q in passages if YEAR.search(q)]
        dated.extend(parse_notices(Profile(passages=passages), url, year, day)[0])

    stats = run(people, client, workers, process)
    papers = {}
    for g in people.values():
        for rid, p in g.items():
            ad = p["admissions"]
            rows, tips, dated = extras.get(rid, ([], [], []))
            if rows:
                papers[rid] = rows
            if (ad.get("contact") or {}).get("method") == "profile_guidance":
                ad["contact"] = None
            ad["guidance"] = tips[:12]
            for category in [
                "contact_restriction",
                "application_form",
                "email_instructions",
                "application_route",
            ]:
                tip = next((t for t in tips if t["category"] == category), None)
                if tip:
                    if not ad.get("contact"):
                        ad["contact"] = dict(
                            method="profile_guidance",
                            policy=tip["quote"],
                            source=tip["source"],
                            category=category,
                            observed_at=day,
                        )
                    break
            marks = ad["verified_notices"]
            for item in dated:
                identity = (item["year"], item["degree"], item["term_label"])
                if any(
                    r.get("year") == item["year"]
                    and r.get("degree") == item["degree"]
                    and (
                        r.get("term_label") == item["term_label"]
                        or not r.get("term_label")
                        or r.get("source") == item["source"]
                    )
                    for r in marks
                ):
                    continue
                if any(
                    (r["year"], r["degree"], r["term_label"]) == identity
                    and r["status"] != item["status"]
                    for r in dated
                ):
                    continue
                if item["degree"] == "summer":
                    if (
                        item["status"] == "looking"
                        and item["term_label"].startswith("Summer ")
                        and item["year"] >= year
                        and not ad.get("summer_or_visiting")
                    ):
                        ad["summer_or_visiting"] = dict(
                            note=item["note"],
                            source=item["source"],
                            status="term_specific_interns",
                            term_label=item["term_label"],
                            observed_at=day,
                        )
                    continue
                marks.append(item)
    for group in people.values():
        for p in group.values():
            notes = p["admissions"]["verified_notices"]
            p["admissions"]["verified_notices"] = unique_notices(notes)
    return papers, stats


def confirmed_title_links(p, doc, url, day, anchors):
    """Verify one work even if a bibliography uses a longer given name.

    Do not promote a short byline to a global name alias. A paper needs an
    identical linked title and arXiv number on the person's named page and
    personal publication list, plus a full byline and unambiguous year.
    """
    from .alumni import key

    end = int(day[:4])
    for a in doc.xpath("//a[@href]"):
        href = weburl(url, a.get("href"))
        if not href or not (m := ARXIV.search(href)) or m[1] not in anchors:
            continue
        title, source = anchors[m[1]]
        if source == url:
            continue
        for node in list(a.iterancestors())[:4]:
            if node.tag not in ("p", "li", "tr", "div"):
                continue
            q = text(node)
            if len(q) > 850:
                break
            if title.lower() not in q.lower():
                continue
            years = set(YEAR.findall(q))
            if len(years) != 1 or int(next(iter(years))) != 2000 + int(m[1][:2]):
                break
            byline = q[: q.lower().index(title.lower())]
            if len(byline) > 390 or re.search(
                r"\b(?:advised|student|award|talk|news|recommended|reading)\b",
                byline,
                re.I,
            ):
                break
            for n in names_for(p):
                parts = (n or "").split()
                if len(parts) < 2 or len(key(parts[0])) < 4:
                    continue
                found = re.search(
                    r"(?<!\w)(?:[A-Z]\.\s*)?"
                    + re.escape(parts[0])
                    + r"[a-z]{0,6}\s+"
                    + re.escape(parts[-1])
                    + r"(?!\w)",
                    byline,
                    re.I,
                )
                if not found:
                    continue
                w = make(
                    title,
                    next(iter(years)),
                    "arXiv",
                    href,
                    "preprint",
                    evidence(
                        "homepage",
                        url,
                        author=found[0],
                        authorship="paired_bibliography_and_title",
                        faculty_url=source,
                        arxiv=m[1],
                        excerpt=q[:600],
                    ),
                    end - 4,
                    end,
                    "10.48550/arxiv." + m[1],
                )
                if w:
                    yield w
                break
            break


def unique_notices(notes):
    """Ignore display query parameters, not changes of owner, term, or decision."""
    from urllib.parse import parse_qsl, urlsplit

    known = set()
    result = []
    for x in notes:
        u = urlsplit(x.get("source") or "")
        params = tuple(
            sorted(
                (k, v)
                for k, v in parse_qsl(u.query)
                if k != "pli" and not k.startswith("utm_")
            )
        )
        fingerprint = (
            u.hostname,
            u.path.rstrip("/"),
            params,
            x.get("degree"),
            x.get("status"),
            x.get("year"),
            x.get("term_label"),
            clean(x.get("note")),
            x.get("planned_min"),
            x.get("planned_max"),
        )
        if fingerprint in known:
            continue
        known.add(fingerprint)
        result.append(x)
    return result
