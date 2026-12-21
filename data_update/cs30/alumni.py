"""Follow academic group rosters to individually identified alumni and professional histories."""

from __future__ import annotations

import json
import re
import unicodedata
from urllib.parse import urlencode, urlsplit

from lxml import html

from .net import clean, weburl

PHD = re.compile(r"\b(?:Ph\.?\s?D\.?|doctor(?:al|ate))\b", re.I)
MS = re.compile(r"\b(?:M\.?S\.?|MSE|MSc|master(?:'s|’s)?)\b", re.I)
OTHER = re.compile(
    r"\b(?:undergrad\w*|interns?|post[- ]?docs?|postdoctoral|visitors?|visiting|undergrads?|UG|staff|collaborators?)\b",
    re.I,
)
PAST = re.compile(
    r"\b(?:alumn[iau]|alumnae|alum|former|previous|graduated|graduates|past|placements?)\b",
    re.I,
)
GROUP = re.compile(
    r"\b(?:student|graduate|advis[eo]e|member|researcher|lab|group|team)s?\b", re.I
)
MENU = re.compile(
    r"^(?:my |our |lab |group |research )?(?:people|team|members|advisees|students|alumni|former students|group members|research group|lab members|laboratory|lab)(?: page)?$",
    re.I,
)
LAB = re.compile(
    r"^(?:(?:my|our|the) )?(?:[\w-]+ ){0,4}(?:lab|laboratory|research group)$", re.I
)
NO_NAME = re.compile(
    r"\b(?:alumni|alum|masters|UG|visiting|selected|awards?|academic|seminars?|software|engineers?|developer|corporations?|management|advisors?|lectures?|journal|transactions?|thesis|quantitative|foundation|association|solutions|editor|courses?|contact|information|technology|press|services?|institutes?|center|centre|departments?|resources?|login|recent|program|june|july|spring|fall|EECS|UROP|superurop|research|engineering|sciences?|computer|students?|faculty|professor|university|assistant|associate|researcher|postdoc|PhD|Google|Microsoft|Meta|senior|manager|staff|home|webpage|website|award|fellow|adviser|advisor|members|team|education|employment|thesis|dissertation|lab|school|department|college|collaboration|current|graduated|project|group|now|internship|currently|careers?|apply|details|more|here|first|formerly|papers?|life|people)\b",
    re.I,
)
DEGREE_JOB = re.compile(
    r"\b(?:Ph\.?D\.?|doctorate|master(?:'s)?|bachelor(?:'s)?|B\.?S\.?|M\.?S\.?|professor|engineer|research(?:er| scientist)|scientist|postdoc\w*|fellow|lecturer|director|intern(?:ship)?|faculty|employment)\b",
    re.I,
)
PROF_HEAD = re.compile(
    r"^(?:selected |professional |prior |previous |academic |research |work )?(education|experience|employment|positions|appointments|career|internships)(?: and (?:training|experience|employment))?\s*:?$",
    re.I,
)
BAD_HOST = re.compile(
    r"(?:^|\.)(?:linkedin\.com|twitter\.com|x\.com|facebook\.com|scholar\.google\.[a-z.]+|youtube\.com|doi\.org|arxiv\.org|dblp\.org|github\.com|semanticscholar\.org|acm\.org)$"
)


def text(e):
    return clean(" ".join(e.itertext())) if e is not None else ""


def key(s):
    return "".join(
        c for c in unicodedata.normalize("NFKD", s or "").casefold() if c.isalnum()
    )


def plausible(n):
    n = clean(n).strip(" ,:·•").removeprefix("Dr. ")
    if PAST.search(n) or re.search(
        r"\b(?:advisees?|graduates?|theses|fellow[s]?|placements?|co-advised|undergraduates?|scientists?)\b",
        n,
        re.I,
    ):
        return None
    if (
        not 3 <= len(n) <= 65
        or NO_NAME.search(n)
        or any(x in n for x in ("@", "/", ":", "→", "|"))
    ):
        return None
    if re.fullmatch(r"[\u3400-\u9fff]{2,6}", n):
        return n
    words = n.split()
    if not 2 <= len(words) <= 6:
        return None
    if not all(
        re.fullmatch(r"[^\W\d_][\w.'’ʼ-]*", w, re.UNICODE)
        and not any(c.isdigit() for c in w)
        and (
            w[0].isupper()
            or w in {"van", "von", "de", "da", "der", "del", "la", "bin", "al"}
        )
        for w in words
    ):
        return None
    return n


def tree(body, *, keep_navigation=False):
    if not body or b"<" not in body[:600] or body[:4] == b"%PDF":
        return None
    try:
        doc = html.fromstring(
            body, parser=html.HTMLParser(encoding="utf-8", recover=True)
        )
    except (ValueError, html.etree.ParserError):
        return None
    exclude = "//footer|//aside|//script|//style|//noscript"
    if not keep_navigation:
        exclude += "|//nav|//*[@role='navigation']"
    for main in doc.xpath(
        "//main[ancestor::nav or ancestor::footer or ancestor::*[@role='navigation']]"
    ):
        doc.append(main)
    for el in doc.xpath(exclude):
        if el is doc:
            return None
        el.drop_tree()
    return doc


def degree(s):
    return "PhD" if PHD.search(s) else "MS" if MS.search(s) else None


def person_url(url):
    u = weburl(url)
    if not u:
        return None
    parts = urlsplit(u)
    if BAD_HOST.search(parts.hostname or "") or re.search(
        r"\.(?:pdf|jpg|png|zip|svg|docx?)$", parts.path, re.I
    ):
        return None
    return u


def headings_match(doc, name):
    for el in doc.xpath("//h1|//title|//meta[@property='og:title']"):
        label = clean(el.get("content") or text(el))
        if len(label) > 180:
            continue
        for part in re.split(r"\s*[|–—:]\s*|\s+-\s+|\s*\(", label):
            part = re.sub(
                r"^(?:Dr\.? |Prof\.? |Homepage of )|(?:'s|’s)? (?:Homepage|Personal Website|Home Page|PhD|CV|Resume)$",
                "",
                part,
                flags=re.I,
            )
            if key(part) == key(name):
                return True
    return False


def scoped_nav_links(body, base):
    """Use navigation only inside the same personal/lab site or its URL subtree."""
    doc = tree(body, keep_navigation=True)
    if doc is None:
        return {}
    here = urlsplit(base)
    top = [p for p in here.path.split("/") if p]
    shared = (here.hostname or "").endswith(".edu") and (
        (here.hostname or "").count(".") == 1
        or (here.hostname or "").split(".")[0]
        in {
            "www",
            "cs",
            "cse",
            "eecs",
            "engineering",
            "people",
            "faculty",
            "users",
            "www-cs",
        }
    )
    if shared and (
        not top
        or not top[0].startswith("~")
        and top[0] not in {"~", "labs", "lab", "groups", "group", "research"}
    ):
        return {}
    scope = (
        "/" + "/".join(top[:1] if top and top[0].startswith("~") else top[:2]) + "/"
        if shared
        else "/"
    )
    return {
        u: label
        for nav in doc.xpath("//nav|//*[@role='navigation']")
        for u, label in group_links(nav, base).items()
        if urlsplit(u).hostname == here.hostname and urlsplit(u).path.startswith(scope)
    }


def group_links(doc, base):
    root = next(iter(doc.xpath(".//main")), doc)
    out = {}
    for a in root.xpath(".//a[@href]"):
        label = clean(text(a) or a.get("aria-label") or a.get("title")).strip(" →›»↗:|")
        link = person_url(weburl(base, a.get("href")))
        if (
            not link
            or link == base
            or not (
                MENU.fullmatch(label)
                or LAB.fullmatch(label)
                or (
                    len(label) < 95
                    and re.search(
                        r"\bI (?:co-)?(?:lead|direct|run|head)\b",
                        text(a.getparent())[:320],
                        re.I,
                    )
                    and declares_lab(doc, base, link)
                )
                or (
                    within_site(base, link)
                    and re.fullmatch(
                        r"(?:(?:current|graduate|Ph\.?D\.?|my|our|group|lab)\s+){1,3}(?:students|members|advisees|researchers|team|people)(?: and alumni)?",
                        label,
                        re.I,
                    )
                )
                or (
                    re.search(
                        r"\b(?:lab|laboratory|research group|research team)\b",
                        label,
                        re.I,
                    )
                    and len(label) <= 85
                    and not a.xpath("ancestor::nav|ancestor::footer|ancestor::header")
                    and declares_lab(doc, base, link)
                )
                or re.fullmatch(
                    r"(?:lab |group )?(?:demographics|diversity report|annual report)",
                    label,
                    re.I,
                )
            )
        ):
            continue
        if re.search(
            r"/(?:admissions|student-life|about-us/leadership|all-faculty)(?:/|$)",
            urlsplit(link).path,
            re.I,
        ):
            continue
        out[link] = label
    return out


def within_site(base, target):
    here, dest = urlsplit(base), urlsplit(target)
    if here.hostname != dest.hostname:
        return False
    path = here.path.rstrip("/")
    if re.search(r"/[^/]*\.[a-z0-9]+$", path, re.I):
        path = path.rpartition("/")[0]
    if (here.hostname or "").endswith(".edu") and re.search(
        r"/(?:people|faculty|staff|directory|profiles?)$", path, re.I
    ):
        return False
    if not path:
        host = here.hostname or ""
        return not (
            host.endswith(".edu")
            and (
                host.count(".") <= 1
                or host.split(".")[0]
                in {
                    "www",
                    "cs",
                    "cse",
                    "eecs",
                    "ece",
                    "engineering",
                    "people",
                    "users",
                    "faculty",
                    "homes",
                    "web",
                    "www-cs",
                }
            )
        )
    return dest.path == path or dest.path.startswith(path + "/")


def leader_evidence(doc, names):
    labels = {key(n) for n in names if n}
    for named in doc.xpath("//h1|//h2|//h3|//h4|//a[@href]"):
        if key(text(named)) not in labels:
            continue
        previous = named.xpath(
            "(preceding::h1|preceding::h2|preceding::h3|preceding::h4)[last()]"
        )
        if previous and re.fullmatch(
            r"(?:our |lab )?(?:principal investigators?|group leaders?|PIs?|faculty / lead)",
            text(previous[0]),
            re.I,
        ):
            return text(previous[0]) + " · " + text(named)
    for e in doc.xpath("//h1|//h2|//h3|//h4|//h5|//strong|//b|//dt|//p"):
        t = text(e)
        if len(t) > 210:
            continue
        if not re.search(
            r"\b(?:principal investigator|faculty lead|faculty director|group leader|lab director|co-director|PI|faculty / lead)\b",
            t,
            re.I,
        ):
            continue
        nearby = e.xpath("following-sibling::*[1]|preceding-sibling::*[1]")
        for piece in (t, *(text(n) for n in nearby)):
            if len(piece) < 130 and any(
                label and label in key(piece) for label in labels
            ):
                return t + " · " + piece
    return None


def declares_lab(doc, base, target):
    for a in doc.xpath(".//a[@href]"):
        if not text(a) or weburl(base, a.get("href")) != target:
            continue
        if re.fullmatch(
            r"my (?:research )?(?:lab|laboratory|group|students|advisees|team)",
            text(a),
            re.I,
        ):
            return text(a)
        parent = a.getparent()
        if parent is None or len(text(parent)) > 1300:
            continue
        before = text(parent).partition(text(a))[0]
        m = re.search(
            r"\b(?:I (?:currently |also |jointly )?(?:(?:co[- ]?)?(?:lead|direct|run|head)|am (?:the |a )?(?:founding |faculty |co-)?(?:director|PI|head|principal investigator) of)|my (?:research |lab )?(?:group|lab|students|laboratory)(?:'s|’s)?(?: (?:website|homepage|page|is))?|I established)[: ,–-]+[^.!?]{0,65}$",
            before,
            re.I,
        )
        if m:
            return (m[0] + text(a))[:220]
    return None


def group_by_identity(rows):
    by_name = {}
    by_link = {}
    for row in rows:
        name = key(row["name"])
        by_name.setdefault(name, []).append(row)
        if row.get("linked_profile"):
            u = urlsplit(row["linked_profile"])
            marker = (
                u.netloc.casefold().removeprefix("www."),
                u.path.rstrip("/"),
                u.query,
            )
            by_link.setdefault(marker, set()).add(name)
    for candidates in by_link.values():
        names = sorted(n for n in candidates if n in by_name)
        if len(names) < 2:
            continue
        variants = [by_name[n][0]["name"].split() for n in names]
        if (
            any(len(v) < 2 for v in variants)
            or len({(key(v[0])[:2], key(v[-1])) for v in variants}) != 1
        ):
            continue
        primary = max(names, key=len)
        for n in names:
            if n != primary:
                by_name[primary].extend(by_name.pop(n))
    return by_name


def evidence_record(name, role, quote, source, url=None, relation="group_alumnus"):
    return dict(
        name=name,
        degree=role,
        roster_quote=quote[:1100],
        roster_source=source,
        linked_profile=person_url(url) if url else None,
        relationship=relation,
    )


def current_members(doc, url, names):
    """Read narrowly scoped student lists, structured school cards and team grids."""

    def active(head):
        # A sibling such as "Postdocs" must not hide a higher "Lab Alumni" heading.
        if re.search(r"\bcurrent\b", text(head), re.I):
            return True
        level = int(head.tag[1]) if head.tag in ("h1", "h2", "h3", "h4", "h5") else 6
        for rank in range(1, min(4, level)):
            above = head.xpath(f"preceding::h{rank}[1]")
            if above and PAST.search(text(above[0])):
                return False
        return True

    for h in doc.xpath("//h1|//h2|//h3"):
        if not re.fullmatch(
            r"(?:meet (?:our|the) team|(?:current |lab |group )?members|current team)",
            text(h),
            re.I,
        ) or not active(h):
            continue
        block = h.getnext()
        if (
            block is None
            or block.tag not in ("div", "ul")
            or block.xpath(".//h1|.//h2|.//h3")
        ):
            continue
        for card in block.xpath("./div|./li"):
            q = text(card)
            if (
                len(q) > 115
                or PAST.search(q)
                or re.search(r"→|->|now at|20\d\d\s*[-–]\s*20\d\d", q, re.I)
            ):
                continue
            m = re.fullmatch(
                r"(.{3,60}?)\s+((?:Ph\.?D\.?|doctoral|masters?|graduate|undergraduate) students?|postdoc(?:toral (?:researcher|fellow))?)(?:\s+20\d\d\s*[-–]\s*present)?",
                q,
                re.I,
            )
            if not m:
                continue
            name = plausible(m[1])
            if not name or key(name) in {key(n) for n in names}:
                continue
            if not any(key(name) in key(v) for v in card.xpath(".//img/@alt")):
                continue
            links = card.xpath(".//a[@href]/@href")
            link = person_url(weburl(url, links[0])) if links else None
            yield dict(
                name=name,
                listed_role=m[2],
                source=url,
                quote=q,
                profile=link,
                method="named_student_section",
            )
    for head in doc.xpath("//h1|//h2|//h3|//h4|//h5|//strong|//b"):
        label = text(head).rstrip(":").strip()
        if not re.fullmatch(
            r"(?:(?:my|our) )?(?:current )?(?:(?:Ph\.?\s?D\.?|doctoral|masters?|MS|graduate|undergraduate) (?:students?|advisees?|researchers?|candidates?)|postdocs?|postdoctoral (?:fellows?|scholars?|researchers?)|current students|current advisees|my students|(?:current )?advisees|current group members|current team members|students and postdocs)(?: \(\d+\))?",
            label,
            re.I,
        ):
            continue
        if head.xpath("ancestor::li|ancestor::tr"):
            continue
        if not active(head):
            continue
        if head.xpath(
            "ancestor::*[contains(@id,'alumni') or contains(@class,'alumni') or contains(@id,'former')]"
        ):
            continue
        prior = head.xpath("preceding::*[self::h1 or self::h2 or self::h3][1]")
        if (
            prior
            and PAST.search(text(prior[0]))
            and "current" not in label.lower()
            and (not re.fullmatch("h[1-3]", head.tag) or prior[0].tag < head.tag)
        ):
            continue
        parent = head.getparent()
        if (
            parent is not None
            and parent.tag == "p"
            and parent.xpath("./br")
            and text(parent).startswith(label)
        ):
            # A label and student names separated by line breaks are in one paragraph.
            for a in parent.xpath(".//a[@href]"):
                name = plausible(text(a))
                if (
                    name
                    and key(name) not in {key(n) for n in names}
                    and not PAST.search(text(parent))
                    and len(text(parent)) < 600
                ):
                    yield dict(
                        name=name,
                        listed_role=label,
                        source=url,
                        quote=text(parent),
                        profile=person_url(weburl(url, a.get("href"))),
                        method="named_student_section",
                    )
            continue
        anchor = (
            parent
            if parent is not None
            and parent.tag in ("p", "div")
            and text(parent) == text(head)
            else head
        )
        block = anchor.getnext()
        if block is None or block.tag not in (
            "ul",
            "ol",
            "div",
            "table",
            "section",
            "p",
        ):
            continue
        # Stop before links to alumni, staff, faculty or opportunities.
        if any(
            re.search(
                r"\b(?:former|alumni|faculty|staff|previous|postdocs?|undergraduates?|students?|past|openings|opportunities)\b",
                text(h),
                re.I,
            )
            for h in block.xpath(".//h1|.//h2|.//h3|.//h4")
            if not h.xpath(".//a[@href]")
        ):
            continue
        if block.tag in ("ul", "ol"):
            entries = block.xpath("./li")
        elif block.tag == "table":
            entries = block.xpath("./tr|./tbody/tr")
        elif block.tag == "p":
            entries = [block]
        else:
            entries = block.xpath("./div|./article|./ul/li|./p")
        for entry in entries:
            q = text(entry)
            if (
                len(q) > 300
                or PAST.search(q)
                or re.search(
                    r"→|->|now at|placement|thesis|defended|alumn|co-advisor|co-adviser|looking for|hiring|apply|prospective|graduat(?:ed|ing)|left the|20\d\d\s*[-–]\s*20\d\d",
                    q,
                    re.I,
                )
            ):
                continue
            anchors = entry.xpath(".//a[@href]")
            labels = entry.xpath(".//h3|.//h4|.//h5|.//h6|.//strong|.//b")
            candidates = anchors[:1] + labels[:1]
            name = next(
                (
                    n
                    for el in candidates
                    if (n := plausible(text(el))) and q.startswith(n)
                ),
                None,
            )
            if (
                not name
                and entry.tag == "li"
                and not anchors
                and not labels
                and q.count(" ") <= 3
            ):
                name = plausible(q)
            link = (
                person_url(weburl(url, anchors[0].get("href")))
                if anchors and text(anchors[0]) == name
                else None
            )
            if name:
                name = re.sub(r"\s+(?:CS|EECS|ECE|CSE|MS|EE)$", "", name)
            if (
                name
                and q.startswith(name)
                and key(name) not in {key(n) for n in names}
                and not re.search(
                    r"\b(?:read|bio|lab|collaborators?|positions?|group|learn|profile|join|graduating|interns?|projects?|recent|programs?)\b",
                    name,
                    re.I,
                )
            ):
                yield dict(
                    name=name,
                    listed_role=label,
                    source=url,
                    quote=q,
                    profile=link,
                    method="named_student_section",
                )


def legacy(group):
    found = []
    # An old member row can contain an employer in the name column. Its URL is re-read separately.
    for a in group.get("alumni_outcomes", []):
        if a.get("method") == "roster_outcome":
            continue
        d = a.get("details") or {}
        q = a.get("quote") or " · ".join(str(x) for x in d.values() if x is not None)
        first = re.split(
            r"\s*[(,:;→|]|\s+[-–—]>?\s+|\s+\b(?:Ph\.?D\.?|MS|MSE|at|now|20\d{2})\b",
            q,
            maxsplit=1,
            flags=re.I,
        )[0]
        name = plausible(d.get("name") or first)
        if re.search(
            r"\bvisiting (?:Ph\.?D|student|scholar)|\bresearch assistant\b",
            re.split(r"→|->", q)[0],
            re.I,
        ):
            continue
        if re.search(r"\bon (?:a )?leave\b", q, re.I):
            continue
        if name and (
            not OTHER.search(q.split("→")[0])
            or degree(d.get("degree", "") or q.split("→")[0])
        ):
            found.append(
                evidence_record(
                    name, d.get("degree") or degree(q.split("→")[0]), q, a["source"]
                )
            )
    return found


def roster_entries(doc, url, known=(), individual=False):
    root = next(iter(doc.xpath("//main|//article")), doc)
    known = {key(rec["name"]): rec for rec in known}
    scope = ""
    sub = ""
    container = None
    found = []
    for e in root.iter():
        if not isinstance(e.tag, str):
            continue
        tag = e.tag.lower()
        if (
            container is not None
            and container not in e.iterancestors()
            and e is not container
        ):
            scope, sub, container = "", "", None
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "dt", "summary"):
            line = text(e)
            if 2 < len(line) < 85 and (
                not e.xpath("ancestor::li|ancestor::tr")
                or (e.getparent() is not None and e.getparent().xpath("./ul|./ol"))
            ):
                if re.search(
                    r"\b(?:publications?|papers?|teaching|courses?|awards?|contact|service|press|honors?|current|news)\b",
                    line,
                    re.I,
                ):
                    scope, sub, container = "", "", None
                elif re.fullmatch(
                    r"(?:graduated )?(?:Ph\.?D\.?|masters?|MS|undergrad|UG) (?:student|alum)[!.]?",
                    line,
                    re.I,
                ):
                    continue
                elif PAST.search(line) and (
                    GROUP.search(line)
                    or re.fullmatch(
                        r"(?:Ph\.?D\.? |MS |lab |group )?(?:alum|alumni|graduates|placements?)\s*:?",
                        line,
                        re.I,
                    )
                ):
                    scope = line
                    container = next(
                        iter(e.xpath("ancestor::li[1]|ancestor::section[1]")[::-1]),
                        None,
                    )
                    sub = ""
                elif tag.startswith("h") and scope:
                    if (degree(line) or OTHER.search(line)) and not re.search(
                        "current|prospective", line, re.I
                    ):
                        sub = line
                    elif tag in ("h1", "h2") or not plausible(line):
                        scope = ""
                        sub = ""
                elif re.match(
                    r"^(?:current (?:members|students)|publications|selected papers|teaching|courses|professional service|awards|current PhD)",
                    line,
                    re.I,
                ):
                    scope = ""
                    sub = ""
        if tag not in ("li", "tr", "p", "h3", "h4", "div", "a"):
            continue
        if tag == "li" and e.xpath("ancestor::li"):
            parent_li = e.xpath("ancestor::li[1]")[0]
            label = clean(parent_li.text) or text(
                next(iter(parent_li.xpath("./strong|./b")), None)
            )
            if not (
                len(label) < 100
                and (PAST.search(label) or GROUP.search(label) or degree(label))
            ):
                continue
        if tag == "a":
            # In a card "Student (w/ Advisor)", only the first name is the alumnus.
            parent = e.getparent()
            if parent is None or not key(text(parent)).startswith(key(text(e))):
                continue
            if e.xpath(
                "ancestor::li|ancestor::p|ancestor::tr|ancestor::h3|ancestor::h4|ancestor::blockquote"
            ):
                continue
            if not re.search(
                r"card|person|student|member|alum|what", parent.get("class", ""), re.I
            ):
                continue
            e = parent
        if tag == "div" and (
            len(e) > 8
            or not re.search(
                r"(?:^|[-_ ])(?:person|student|alumn\w*|member|what)(?:$|[-_ ])",
                e.get("class", ""),
                re.I,
            )
        ):
            continue
        q = text(e)
        if not 3 <= len(q) <= 1100:
            continue
        if re.search(r"\bon (?:a )?leave\b", q, re.I) or e.xpath(
            "ancestor::blockquote"
        ):
            continue
        subject = e
        cards = e.xpath(
            ".//*[contains(concat(' ',normalize-space(@class),' '),' tmm_names ')]"
        )
        if len(cards) > 1:
            continue
        if cards:
            subject = cards[0]
        if tag == "tr":
            cells = e.xpath("./td")
            if not cells:
                continue
            subject = cells[0]
        if e.xpath(".//th") or re.search(
            r"\b(?:first author|et al\.|doi.org/)\b", q, re.I
        ):
            continue
        anchors = subject.xpath(".//a[@href]")
        names = []
        for a in anchors:
            n = plausible(clean(a.text)) or plausible(text(a))
            if n:
                names.append((n, weburl(url, a.get("href"))))
        if not scope and not any(key(n) in known for n, _ in names):
            continue
        if q.count("→") > 5 or len(names) > 6:
            continue
        if not names and scope and tag != "a":
            bold = next(iter(subject.xpath("./strong|./b")), None)
            subject_text = (
                text(bold)
                if bold is not None and key(text(subject)).startswith(key(text(bold)))
                else text(subject)
            )
            if tag not in ("tr", "li", "div", "h3", "h4") and not (
                bold is not None or re.search(r"Ph\.?D|→|->", subject_text, re.I)
            ):
                continue
            if re.match(r"^[^,]{2,65},\s*[A-Z][a-z]+\s+[A-Z][a-z]+[, :]", subject_text):
                continue
            first = re.split(
                r"\s*[(,:;→|]|\s+[-–—]\s+|\s+\b(?:Ph\.?D\.?|MS|20\d{2})\b",
                subject_text,
                maxsplit=1,
                flags=re.I,
            )[0]
            n = plausible(first)
            if n:
                names = [(n, None)]
        for n, href in names:
            rec = known.get(key(n))
            if not scope and rec:
                found.append(
                    {**rec, "linked_profile": person_url(href) if href else None}
                )
                continue
            if not scope:
                continue
            # Inline co-advisors, thesis authors and award links occur inside alumni entries.
            if not key(q).startswith(key(n)) or (
                tag == "div"
                and e.xpath(
                    "./div[contains(@class,'person') or contains(@class,'row')]"
                )
            ):
                continue
            prefix = re.split(r"→|->|\bnow\b|\bthen\b", q, maxsplit=1, flags=re.I)[0]
            if OTHER.search(sub or scope) or (
                OTHER.search(prefix) and not degree(sub or scope)
            ):
                continue
            if re.search(
                r"\bvisiting (?:Ph\.?D|student|scholar)|\bresearch assistant\b",
                prefix,
                re.I,
            ) and not re.search(r"Ph\.?D.{0,10}(?:graduated|degree)", prefix, re.I):
                continue
            role = degree(sub or scope) or degree(prefix[:130])
            if tag in ("h3", "h4"):
                siblings = e.xpath("following-sibling::*[1][self::h3 or self::h4]")
                if siblings and re.fullmatch(
                    r"(?:graduated )?(?:Ph\.?D\.?|masters?|MS|undergrad|UG) (?:student|alum)[!.]?",
                    text(siblings[0]),
                    re.I,
                ):
                    role = degree(text(siblings[0]))
            rel = (
                "former_advisee"
                if individual
                and re.search(
                    r"advisees|advised|supervised|my (?:former |past |graduated )?(?:PhD |doctoral )?students",
                    scope,
                    re.I,
                )
                else "group_alumnus"
            )
            found.append(
                {
                    **evidence_record(n, role, q, url, href, rel),
                    "section": " · ".join(filter(None, [scope, sub])),
                }
            )
    return found


def experiences(doc, name, url):
    if not headings_match(doc, name):
        return None
    root = next(iter(doc.xpath("//main|//article")), doc)
    kind = None
    lines = []
    seen = set()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if tag in ("h1", "h2", "h3", "h4", "strong", "b"):
            heading = text(el)
            match = PROF_HEAD.fullmatch(heading) if len(heading) < 85 else None
            if match:
                kind = "education" if "education" in heading.lower() else "experience"
            elif tag in ("h1", "h2") or (
                tag in ("h3", "h4")
                and re.search(
                    "publications|awards|teaching|news|projects", heading, re.I
                )
            ):
                kind = None
        if tag not in ("p", "li", "tr", "dd", "div"):
            continue
        if tag == "div" and el.xpath("./div|./p|./li|./ul|./table|./section"):
            continue
        q = text(el)
        if not 15 <= len(q) <= 950 or not DEGREE_JOB.search(q) or "@" in q:
            continue
        if kind:
            snippets = [q]
        else:
            snippets = [
                s
                for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", q)
                if re.search(
                    r"\bI (?:am|was|received|earned|completed|joined|worked|graduated|obtained|held|studied)|\bI[’']m\b",
                    s,
                    re.I,
                )
                or (
                    key(s[: len(name) + 5]).startswith(key(name))
                    and re.search(r"\bis (?:a|an|currently)", s, re.I)
                )
            ]
        for sentence in snippets:
            if re.search(
                r"\b(?:we are|I am|I’m|I.will be) (?:recruiting|hiring|looking|seeking|excited|interested)|prospective students|apply to|want to join",
                sentence,
                re.I,
            ):
                continue
            if (
                len(sentence) > 700
                or not DEGREE_JOB.search(sentence)
                or sentence in seen
            ):
                continue
            seen.add(sentence)
            lines.append(dict(kind=kind or "biography", quote=sentence, source=url))
    return lines


def org_tokens(s):
    return set(re.findall(r"[a-z]{3,}", (s or "").casefold())) - {
        "the",
        "inc",
        "corporation",
        "company",
        "and",
        "of",
        "at",
    }


def orcid_fallback(person, record, client, day):
    """Use ORCID only when a named doctoral education and an independently reported employer agree."""
    words = record["name"].split()
    q = record["roster_quote"]
    result = {"status": "no_corroborated_directory_match"}
    if len(words) < 2 or not PHD.search(record.get("degree") or ""):
        return result
    query = f'given-names:"{words[0]}" AND family-name:"{words[-1]}"'
    uri = "https://pub.orcid.org/v3.0/expanded-search/?" + urlencode(
        {"q": query, "rows": 10}
    )
    reply = client.get(uri)
    result["lookup_source"] = uri
    if not reply.ok:
        return {**result, "status": "orcid_" + reply.error}
    try:
        candidates = json.loads(reply.body).get("expanded-result") or []
    except (TypeError, ValueError, AttributeError):
        return {**result, "status": "orcid_unreadable"}
    org_school = org_tokens(person["school"].split("--")[0])
    quote_tokens = org_tokens(q)
    matches = []
    for c in candidates:
        oid = c.get("orcid-id", "")
        label = " ".join(c.get(x) or "" for x in ("given-names", "family-names"))
        if key(label) != key(record["name"]) or not re.fullmatch(
            r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", oid
        ):
            continue
        orgs = [org_tokens(s) for s in c.get("institution-name") or []]
        if not any(org_school == o for o in orgs) or not any(
            o and o != org_school and o <= quote_tokens for o in orgs
        ):
            continue
        evidence = []
        education_match = False
        employer_match = False
        for typ in ("educations", "employments"):
            endpoint = f"https://pub.orcid.org/v3.0/{oid}/{typ}"
            page = client.get(endpoint)
            if not page.ok:
                continue
            try:
                data = json.loads(page.body)["affiliation-group"]
            except (ValueError, KeyError, TypeError):
                continue
            for group in data:
                for summary in group.get("summaries") or []:
                    v = summary.get(typ[:-1] + "-summary") or {}
                    org = (v.get("organization") or {}).get("name", "")
                    role = v.get("role-title") or ""
                    o = org_tokens(org)
                    if typ == "educations" and o == org_school and PHD.search(role):
                        education_match = True
                    if (
                        typ == "employments"
                        and o
                        and o != org_school
                        and o <= quote_tokens
                    ):
                        employer_match = True
                    if org and role:
                        years = [
                            ((v.get(a + "-date") or {}).get("year") or {}).get("value")
                            for a in ("start", "end")
                        ]
                        evidence.append(
                            dict(
                                kind="education"
                                if typ == "educations"
                                else "experience",
                                quote=" · ".join(
                                    filter(
                                        None,
                                        [
                                            role,
                                            org,
                                            "–".join(str(y) for y in years if y),
                                        ],
                                    )
                                ),
                                source=endpoint,
                            )
                        )
        if education_match and employer_match:
            matches.append(
                dict(
                    status="verified_orcid",
                    profile="https://orcid.org/" + oid,
                    experiences=evidence,
                    checked_at=day,
                    lookup_source=uri,
                )
            )
    return matches[0] if len(matches) == 1 else result
