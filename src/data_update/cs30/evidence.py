"""Small, inspectable rules for named appointments and dated recruitment statements."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from lxml import html as lh

from .alumni import headings_match
from .net import clean, weburl
from .profile_fields import (
    home_candidate,
    named_person,
    portrait_url,
    research,
    same_name,
    schema_people,
    values,
)
from .scholar import profile_id, reported_citations

YEAR = r"20\d{2}"
TERM = re.compile(
    r"\b(fall|autumn|spring|summer|winter)\s*(?:of\s*)?(20\d{2})\b|\b(20\d{2})\s*(fall|autumn|spring|summer|winter)\b",
    re.I,
)
PHD = r"\b(?:Ph\.?\s?D\.?|doctoral)(?![A-Za-z])"
MS = r"\b(?:master(?:[’']?s)?|M\.?\s?S\.?)(?![A-Za-z])"
SUMMER = r"\bsummer (?:20\d{2} )?(?:research |visiting )?(?:interns?\b|internship|students?)|visiting (?:research )?students?|\b(?:research )?interns?(?:ships?)?\b(?=.{0,50}\bsummer\b)"
DEGREES = {
    "PhD": PHD,
    "MS": MS,
    "summer": SUMMER,
    "graduate_unspecified": r"\bgrad(?:uate)?(?=\s+(?:students?|positions?|admissions?))",
}
AVAIL = r"(?:recruit(?:ing)?|admit(?:ting)?|accept(?:ing)?|tak(?:e|ing) (?:on )?|hir(?:e|ing)|look(?:ing)? for|seek(?:ing)?|have (?:one |two |three |multiple |several |\d+ )?(?:funded |open )?(?:openings?|positions?))"
NEG = r"(?:not|no longer|won[’\']t|will not|do not|don[’\']t|cannot|can[’\']t|unable to)\s+(?:be\s+)?(?:currently\s+)?(?:recruit|admit|accept|tak|hir|look|seek)|no\s+(?:new |available |funded )?(?:Ph\.?D\.? |doctoral |student )?(?:positions|openings|slots)"
RANK = re.compile(r"\b(?:professor(?:ship)?|professeur)\b", re.I)
QUAL = re.compile(
    r"\b(?:associate|assistant|teaching|research|clinical|visiting|adjunct|affiliate|distinguished|emerit\w*)\b",
    re.I,
)


def norm(s):
    return re.sub(
        r"[^a-z0-9]",
        "",
        unicodedata.normalize("NFKD", str(s or ""))
        .encode("ascii", "ignore")
        .decode()
        .casefold(),
    )


def normname(n):
    return norm(re.sub(r"\s*\[Tech\]$|\s+\d{4}$", "", n, flags=re.I))


def own_domain(url, school):
    h = urlsplit(url or "").hostname or ""
    d = school["domain"]
    return (
        h == d
        or h.endswith("." + d)
        or any(h == alias or h.endswith("." + alias) for alias in school.get("additional_domains", []))
        or (d == "northeastern.edu" and h.endswith(".neu.edu"))
    )


def names_for(p):
    return [p["name"], *p.get("also_listed_as", [])]


def inactive(title, section=""):
    t = re.sub(
        r"\b(?:president|director|dean|chair|editor(?:.in.chief)?)\s*,?\s+emerit\w*",
        "",
        title or "",
        flags=re.I,
    )
    sec = section.lower()
    if re.search(r"in memoriam|deceased|in memory", t + " " + sec, re.I):
        return "deceased"
    if re.search(r"\bemerit\w*|\bretired\b|^recall faculty", t, re.I) or (
        "emerit" in sec and not re.search("adjunct| and | / ", sec)
    ):
        return "retired"
    if re.search(
        r"\bformer (?:faculty|professor)|^former members?\b", t + " " + sec, re.I
    ):
        return "departed"
    if re.search(
        r"\bincoming\b|\b(?:starting|beginning|joining|arriving)\b.{0,32}\b20\d{2}",
        t,
        re.I,
    ):
        return "future"
    return None


def level(t):
    if not RANK.search(t or ""):
        return ""
    for tag in ("assistant", "associate"):
        if re.search(r"\b" + tag + r"\b", t, re.I):
            return tag
    return "professor"


def role(t, sec=""):
    s = (t + " " + sec).lower()
    if re.search("on leave|sabbatical|visiting", s):
        return "visiting_or_on_leave"
    if re.search(
        "adjunct|affiliate|courtesy|joint|associated faculty|secondary faculty", s
    ):
        return "affiliate_or_adjunct"
    if re.search("teaching|instruction|practice|clinical", s):
        return "teaching_or_practice"
    if re.search("research (?:assistant |associate )?professor|research faculty", s):
        return "research_appointment"
    return "professorial_or_core"


@dataclass
class Profile:
    named: bool = False
    identity_confirmed: bool = False
    passages: list = field(default_factory=list)
    headings: list = field(default_factory=list)
    topics: list = field(default_factory=list)
    statements: list[str] = field(default_factory=list)
    citation_reports: list = field(default_factory=list)
    portrait: str | None = None
    scholar_ids: list[str] = field(default_factory=list)
    unlabelled_scholar_ids: list[str] = field(default_factory=list)
    join_links: list = field(default_factory=list)
    home_links: list = field(default_factory=list)
    pids: list = field(default_factory=list)
    current: str = ""
    end: str = ""
    end_reason: str = ""
    pending: str = ""


def inspect_page(body, url, names, school, linked=False, *, institutional_link=False):
    result = Profile()
    body = (body or b"").removeprefix(b"\xef\xbb\xbf")
    if not body or not body.lstrip().startswith(b"<"):
        return result
    try:
        doc = lh.fromstring(body, parser=lh.HTMLParser(encoding="utf-8", recover=True))
    except (ValueError, lh.etree.ParserError):
        return result
    # Broken menu markup on some school sites nests the entire <main> inside
    # a nav. Preserve it before removing navigation or filtering its links.
    for main in doc.xpath(
        "//main[ancestor::nav or ancestor::footer or ancestor::*[@role='navigation']]"
    ):
        doc.append(main)
    people = list(schema_people(doc, names))
    # Some older academic sites use "Home" as the title and style the name
    # and faculty position as the first two paragraphs.
    top = [
        clean(" ".join(el.itertext()))
        for el in doc.xpath("(//body//p)[position() <= 6]")
    ]
    legacy_heading = (
        clean(doc.xpath("string(//title)")).casefold()
        in ("", "home", "homepage", "home page")
        and len(top) >= 2
        and any(same_name(top[0], name) for name in names)
        and bool(RANK.search(top[1]))
        and bool(re.search(school["school_pattern"], " ".join(top[:6]), re.I))
    )
    result.identity_confirmed = (
        named_person(doc, names)
        or legacy_heading
        or any(headings_match(doc, n) for n in names if n)
        or (
            len(people) == 1
            and any(weburl(url, ref) == url for ref in values(people, "url"))
        )
    )
    # A school card can link to a homepage that uses family-name-first
    # order. Require the named school link, the exact reversed heading and
    # the matching appointment in the page introduction together.
    if not result.identity_confirmed and institutional_link:
        intro = clean(
            " ".join(
                doc.xpath(
                    "//body//text()[not(ancestor::script or ancestor::style or ancestor::nav)]"
                )[:65]
            )
        )[:500]
        backwards = [
            " ".join(reversed(n.split())) for n in names if n and len(n.split()) == 2
        ]
        if (
            backwards
            and RANK.search(intro)
            and re.search(school["school_pattern"], intro, re.I)
        ):
            result.identity_confirmed = named_person(doc, backwards)
    # Profile cards often live in an aside or a personal site's navigation bar.
    # Read identity links before pruning, but don't use nav text as research evidence.
    if result.identity_confirmed:
        result.portrait = portrait_url(doc, url, names, people)
        result.citation_reports = reported_citations(doc, url)
        for ref in values(people, "sameAs"):
            if uid := profile_id(weburl(url, ref)):
                result.scholar_ids.append(uid)
        for ref in values(people, "url"):
            link = weburl(url, ref)
            if link and link != url and not profile_id(link):
                result.home_links.append(link)
        for a in doc.xpath("//a[@href]"):
            href = weburl(url, a.get("href"))
            if not href or href == url:
                continue
            if uid := profile_id(href):
                label = clean(" ".join(a.itertext()))
                tags = [
                    label,
                    *(
                        value
                        for value in a.xpath(
                            "@title|@aria-label|@class|.//img/@alt|.//i/@class|.//svg/@class"
                        )
                        if not value.startswith(("http:", "https:", "//")) and not label
                    ),
                ]
                if (
                    a.get("itemprop") == "sameAs"
                    or label in (uid, href)
                    or label.casefold()
                    in {"publications", "full list of publications", "my publications"}
                    or re.search(
                        r"\b(?:g(?:oogle)?)?scholar\b|^see citations",
                        " ".join(tags),
                        re.I,
                    )
                ):
                    result.scholar_ids.append(uid)
                elif label.casefold() in (
                    "",
                    "view complete list",
                    "full list",
                    "link",
                ):
                    result.unlabelled_scholar_ids.append(uid)
            elif not a.xpath(
                "ancestor::nav|ancestor::footer|ancestor::*[@role='navigation']"
            ) and home_candidate(a, href, names, own_domain(url, school)):
                result.home_links.append(href)
    for e in doc.xpath(
        '//nav|//script|//style|//footer|//noscript|//*[@role="navigation"]'
    ):
        if e is doc:
            return result
        e.drop_tree()
    side_topics, side_statements = [], []
    for e in doc.xpath("//aside"):
        if result.identity_confirmed:
            tags, quotes = research(e, [], [])
            side_topics.extend(tags)
            side_statements.extend(quotes)
        if e is not doc:
            e.drop_tree()
    node = (doc.xpath("//main|//article") or [doc])[0]
    heading = [
        clean(" ".join(e.itertext())) for e in doc.xpath("//title|//h1|//h2")[:15]
    ]
    intro = clean(" ".join(node.itertext()))[:1250]
    first = " ".join(heading[:7])
    norms = [normname(n) for n in names if n]

    def name_in(s):
        key = norm(s)
        return any(len(n) >= 4 and n in key for n in norms)

    result.named = (
        result.identity_confirmed
        or name_in(first)
        or (name_in(intro[:650]) and len([h for h in heading if name_in(h)]) > 0)
    )
    if not result.named and not linked:
        return result
    result.headings = heading
    # Linked headlines about other professors are not appointment or
    # admissions statements by the subject of the profile.
    for box in node.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' related-news ')]"):
        if box.getparent() is not None:
            box.drop_tree()
    paragraphs = []
    seen = set()
    for e in node.xpath(
        ".//p|.//li|.//td|.//h1|.//h2|.//h3|.//h4|.//div[not(div or p or ul or section or article or table)]|.//section[not(div or p or ul)]|.//strong"
    ):
        line = clean(" ".join(e.itertext()))
        if 5 < len(line) <= 1100 and line not in seen:
            paragraphs.append(line)
            seen.add(line)
    # Some academic homepages consist entirely of text and <br> tags.
    if not paragraphs or (len(paragraphs) < 4 and len(intro) > 50):
        paragraphs.extend(
            x.strip()
            for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", intro)
            if 10 < len(x) < 650
        )
    result.passages = paragraphs
    if result.identity_confirmed:
        # Free text immediately after a bio heading isn't part of a paragraph.
        bios = [
            clean(el.tail)
            for el in node.xpath(".//h2|.//h3|.//h4")
            if clean(el.text).casefold() in ("bio", "biography", "about me") and el.tail
        ]
        result.topics, result.statements = research(node, bios + paragraphs, people)
        result.topics = list(dict.fromkeys(result.topics + side_topics))[:16]
        result.statements = list(dict.fromkeys(result.statements + side_statements))[:3]

    for a in node.xpath(".//a[@href]"):
        href = weburl(url, a.get("href"))
        label = clean(" ".join(a.itertext()))
        if not href:
            continue
        m = re.fullmatch(
            r"/(?:pers/hd/[^/]+/|pid/)([\w./-]+?)(?:\.html|\.xml|\.bib)?/?",
            urlsplit(href).path,
        )
        if (
            urlsplit(href).hostname in ("dblp.org", "dblp.uni-trier.de")
            and "/pid/" in href
            and m
            and re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", m[1])
        ):
            if "dblp" in label.lower() or href in label or len(label) < 4:
                result.pids.append(m[1])
        if re.fullmatch(
            r"(?:join (?:us|my (?:lab|group)|our (?:lab|group))|prospective (?:Ph\.?D\.? |graduate |research )?students?|(?:research |PhD )?(?:openings|positions|opportunities)|recruiting|work with (?:us|me))",
            label,
            re.I,
        ):
            result.join_links.append(href)
    result.pids = list(dict.fromkeys(result.pids))
    result.scholar_ids = list(dict.fromkeys(result.scholar_ids))
    result.join_links = list(dict.fromkeys(result.join_links))
    result.home_links = list(dict.fromkeys(result.home_links))
    if not result.named:
        return result
    local = re.compile(school["school_pattern"], re.I)
    for line in paragraphs[:65]:
        if len(line) > 660:
            continue
        departure = re.search(
            r"\bI (?:have |officially |recently )?(retired from|left) (?:my (?:post|position) (?:as (?:a |an )?[^.,;]{2,60} )?at |the faculty (?:at|of) |the )?(?:"
            + school["school_pattern"]
            + r")",
            line,
            re.I,
        )
        if departure:
            result.end = line
            result.end_reason = (
                "retired" if "retired" in departure[1].lower() else "departed"
            )
            break
        if (
            own_domain(url, school)
            and len(line) < 145
            and re.match(
                r"^(?:(?:full|teaching|clinical|senior|research|distinguished|associate|assistant)\s+)*(?:professor\s+emerit|emerit\w*\s+professor)",
                line,
                re.I,
            )
        ):
            result.end = line
            result.end_reason = "retired"
            break
        if (
            (local.search(line) or own_domain(url, school))
            and not re.search(
                r"\bjoin(?:ing)? (?:the )?(?:(?:leadership|editorial|advisory) )?(?:board|committee|journal)\b",
                line,
                re.I,
            )
            and re.search(
                r"\b(?:incoming (?:[a-z]+ ){0,3}professor|(?:I|my (?:lab|group)) (?:will (?:be )?|am |is )(?:join(?:ing)?|mov(?:e|ing) to)\b)",
                line,
                re.I,
            )
            and (
                name_in(line[:100])
                or re.search(r"\b(?:I|my (?:lab|group))\b", line, re.I)
                or len(line) < 110
            )
        ):
            result.pending = line
        if (
            not result.current
            and local.search(line)
            and RANK.search(line)
            and not re.search(
                r"\b(?:was|former|prior|previously|will join|incoming|student (?:of|at)|advised by|advisor is)\b",
                line[:220],
                re.I,
            )
        ):
            if (
                re.search(
                    r"\bI(?: am|[’\']m) (?:currently )?(?:an? |the )?[^.;]{0,90}\bprofessor\b",
                    line,
                    re.I,
                )
                or (
                    name_in(line[:105])
                    and re.search(
                        r"\bis (?:currently )?(?:an? |the )?[^.;]{0,65}\bprofessor",
                        line,
                        re.I,
                    )
                )
                or (
                    own_domain(url, school)
                    and len(line) < 188
                    and re.search("professor", line, re.I)
                )
            ):
                result.current = line
    if (
        not result.current
        and not result.end
        and not result.pending
        and result.identity_confirmed
        and own_domain(url, school)
        and local.search(intro[:380])
        and re.search(
            r"\b(?:department|school) of (?:computer|computing|electrical|information|data)",
            intro[:380],
            re.I,
        )
        and not inactive(intro[:600])
        and not re.search(
            r"\b(?:former|previously|used to|on leave|emerit\w*|before moving|alumnus|visiting)\b",
            intro[:600],
            re.I,
        )
    ):
        # A faculty contact block and a first-person role can be in separate
        # paragraphs. Require the same named, university-hosted page.
        role_line = re.search(
            r"\bI am (?:currently )?(?:an? )?(?:assistant |associate |teaching |research )?professor\b(?: specializing in| of| in)[^.!?]{0,110}",
            intro[:600],
            re.I,
        )
        if role_line and not re.search(
            r"\b(?:at|from|joining|until|formerly)\b", role_line[0], re.I
        ):
            result.current = role_line[0].strip()
    if not result.current and own_domain(url, school):
        for h in heading[1:5] + paragraphs[:8]:
            if (
                5 < len(h) < 150
                and RANK.search(h)
                and not inactive(h)
                and re.match(
                    r"^(?:[A-Z][\w’.-]*\s+){0,5}(?:assistant |associate |teaching |research |distinguished )?professor\b",
                    h,
                    re.I,
                )
                and not re.search(
                    r"\b(?:is|was|won|award|of the year|at (?:another|the university))\b",
                    h,
                    re.I,
                )
            ):
                result.current = h
                break
    return result


WORDS = {
    "zero": 0,
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
NUM = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|zero|a|an)"


def quota(line, degree):
    token = DEGREES[degree]
    m = re.search(
        r"\b(?:(up to|at most|at least)\s+)?("
        + NUM
        + r")(?:\s*(?:[-–—]|to|or)\s*("
        + NUM
        + r"))?\s+(?:(?:new|funded|fully funded|incoming|more)\s+){0,3}(?:"
        + token
        + r")\s*(?:student|candidate|position|opening|intern|slot)",
        line,
        re.I,
    )
    if not m:
        return None, None
    num = lambda w: int(w) if w.isdecimal() else WORDS[w.lower()]
    lower = num(m[2])
    upper = num(m[3]) if m[3] else lower
    if upper < lower:
        return None, None
    if m[2].lower() in ("a", "an") and not m[1] and not m[3]:
        return lower, None
    mod = (m[1] or "").lower()
    return (
        None if mod in ("up to", "at most") else lower,
        None if mod == "at least" else upper,
    )


def parse_notices(profile, url, year, date):
    verified = []
    leads = []
    for para in profile.passages:
        sentences = re.split(
            r"(?<=[!?])\s+|(?<=[a-z0-9)])\.\s+(?=[A-Z])",
            re.sub(r"\s+([.!?])", r"\1", para),
        )
        for raw in sentences:
            line = clean(raw)
            if not 14 <= len(line) <= 620:
                continue
            ds = [d for d, p in DEGREES.items() if re.search(p, line, re.I)]
            if len(ds) > 1 and "graduate_unspecified" in ds:
                ds.remove("graduate_unspecified")
            # Isolate an explicit enrollment term from a dated news label.
            quote = line
            line = re.sub(
                r"^\((?:fall|spring|summer|winter) 20\d{2}\)\s*(?=I |We )",
                "",
                line,
                flags=re.I,
            )
            line = re.sub(
                r"\b20\d{2}[-–]20\d{2} application cycle\s*(?=\(enrollment for )",
                "application cycle ",
                line,
                flags=re.I,
            )
            if re.search(
                r"\b(?:moving to|left the|former student|accepted a|applying for|looking for a (?:new )?(?:PhD|doctoral) (?:program|advisor)|admitted to)\b",
                line,
                re.I,
            ):
                continue
            neg = bool(re.search(NEG, line, re.I))
            closed_slots = bool(
                re.search(
                    r"\b(?:I|we)\s+(?:do not|don['’]t|will not)\s+have\s+(?:any |current |new )*.{0,55}\b(?:positions|openings|slots)\b",
                    line,
                    re.I,
                )
            )
            neg = neg or closed_slots
            action = bool(re.search(r"\b" + AVAIL, line, re.I))
            tm = TERM.findall(line)
            if not ds or not (action or neg):
                continue
            if (
                not closed_slots
                and re.search(r"\b(?:predoctoral|postdoctoral|postdoc)\b", line, re.I)
                and not re.search(
                    r"\b(?:Ph\.?D\.?|doctoral|masters?|M\.?S\.?)\s+(?:student|position|opening|candidate)",
                    line,
                    re.I,
                )
            ):
                continue
            if re.search(
                r"(?i)\b(?:our graduate program|the department|my colleague|my former|we (?:recruited|admitted)|students who are looking for)\b",
                line,
            ):
                continue
            future = bool(
                re.search(
                    r"\b(?:I|we)\s+(?:(?:am|are|will|plan to|intend to|have|do|am planning to|are planning to|expect to|hope to)\s+)?(?:currently\s+|actively\s+|also\s+|always\s+|be\s+)*"
                    + AVAIL
                    + r"|\b(?:I'm|I’m|we're|we’re)\s+(?:currently\s+|actively\s+|also\s+)*"
                    + AVAIL
                    + r"|\b(?:my|our) (?:group|lab) (?:is|will be|will)\s+"
                    + AVAIL,
                    line,
                    re.I,
                )
            )
            if not future and re.fullmatch(
                r"(?:[\W_]*)(?:Recruiting|Hiring|Seeking)\s+(?:new |funded |motivated )?(?:Ph\.?D\.?|MS|doctoral|summer research)\s+(?:students?|interns?)\s+(?:for|in|starting)\s+(?:fall|spring|summer|winter) 20\d{2}[.!]?",
                line,
                re.I,
            ):
                future = True
            matches = {
                (int(y or y2), (term or term2).capitalize())
                for term, y, y2, term2 in tm
            }
            if not matches and (
                intake := re.search(
                    r"\b(?:for|starting (?:in )?|to start in)\s*(?:the )?(20\d{2})(?![-–/])(?:\b(?:\s+onward)?[.!]?$| (?=intake|entry|cohort|admission))",
                    line,
                    re.I,
                )
            ):
                matches.add((int(intake[1]), "Intake"))
            if not matches:
                school_year = re.search(
                    r"\b(?:for (?:the )?)?(20\d{2}) academic year\b", line, re.I
                )
                if school_year:
                    matches.add((int(school_year[1]), "Academic year"))
            ambiguous = bool(
                re.search(
                    r"\b(?:if funding|might|unsure|may or may not|depending|subject to|pending funding|undergraduate admissions|no longer available|filled|closed|possibly|potentially)\b",
                    line,
                    re.I,
                )
            )
            # Only publish statements made by the owner with a unique, explicit intake term.
            explicit_neg = (
                closed_slots
                or neg
                and bool(
                    re.search(
                        r"\b(?:I|we|my (?:lab|group)|our (?:lab|group))(?:(?: am| are| have| is| currently| still| will| do| can| be|[’']m|[’']re)\s*|\s+){1,4}(?:"
                        + NEG
                        + r")",
                        line,
                        re.I,
                    )
                )
            )
            if (
                len(matches) != 1
                or len(set(re.findall(YEAR, line))) > 1
                or not (future or explicit_neg)
                or (neg and not explicit_neg)
                or ambiguous
                or (neg and re.search(r"\b(?:except|but|however)\b", line, re.I))
            ):
                if len(leads) < 5:
                    leads.append({"quote": line, "source": url, "checked": date})
                    continue
                continue
            y, term = matches.pop()
            if not year - 1 <= y <= year + 3:
                continue
            for degree in ds:
                if degree == "summer" and len(ds) > 1:
                    continue
                lo, hi = quota(line, degree) if not neg else (None, None)
                verified.append(
                    dict(
                        year=y,
                        degree=degree,
                        status="not_recruiting"
                        if neg
                        else "considering"
                        if lo == 0
                        else "looking",
                        planned_min=lo,
                        planned_max=hi,
                        source=url,
                        note=quote,
                        source_excerpt=quote,
                        term_label=f"{term} {y}",
                        observed_at=date,
                        method="dated_first_party_statement",
                    )
                )
    return verified, leads
