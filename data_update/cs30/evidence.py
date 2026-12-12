"""Small, inspectable rules for named appointments and dated recruitment statements."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from lxml import html as lh

from .alumni import headings_match
from .net import clean, image_url, weburl
from .scholar import profile_id

YEAR = r"20\d{2}"
TERM = re.compile(
    r"\b(fall|autumn|spring|summer|winter)\s*(?:of\s*)?(20\d{2})\b|\b(20\d{2})\s*(fall|autumn|spring|summer|winter)\b",
    re.I,
)
PHD = r"\b(?:Ph\.?\s?D\.?|doctoral)(?![A-Za-z])"
MS = r"\b(?:master(?:[’']?s)?|M\.?\s?S\.?)(?![A-Za-z])"
SUMMER = r"\bsummer (?:20\d{2} )?(?:research |visiting )?(?:interns?\b|internship|students?)|visiting (?:research )?students?"
DEGREES = {
    "PhD": PHD,
    "MS": MS,
    "summer": SUMMER,
    "graduate_unspecified": r"\bgrad(?:uate)?(?=\s+(?:students?|positions?|admissions?))",
}
AVAIL = r"(?:recruit(?:ing)?|admit(?:ting)?|accept(?:ing)?|tak(?:e|ing) (?:on )?|hir(?:e|ing)|look(?:ing)? for|seek(?:ing)?|have (?:one |two |three |\d+ )?(?:funded )?(?:openings?|positions?))"
NEG = r"(?:not|no longer|won[’\']t|will not|do not|don[’\']t|cannot|can[’\']t|unable to)\s+(?:be\s+)?(?:currently\s+)?(?:recruit|admit|accept|tak|hir|look|seek)|no\s+(?:new |available |funded )?(?:Ph\.?D\.? |doctoral |student )?(?:positions|openings|slots)"
RANK = re.compile(r"\b(?:professor(?:ship)?|professeur)\b", re.I)
QUAL = re.compile(
    r"\b(?:associate|assistant|teaching|research|clinical|visiting|adjunct|affiliate|distinguished|emerit\w*)\b",
    re.I,
)


def norm(s):
    return re.sub(
        r"[^a-z0-9]", "", unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().casefold()
    )


def normname(n):
    return norm(re.sub(r"\s*\[Tech\]$|\s+\d{4}$", "", n, flags=re.I))


def own_domain(url, school):
    h = urlsplit(url or "").hostname or ""
    d = school["domain"]
    return h == d or h.endswith("." + d) or (d == "northeastern.edu" and h.endswith(".neu.edu"))


def names_for(p):
    return [p["name"], *p.get("also_listed_as", [])]


def inactive(title, section=""):
    t = re.sub(
        r"\b(?:president|director|dean|chair|editor(?:.in.chief)?)\s*,?\s+emerit\w*", "", title or "", flags=re.I
    )
    sec = section.lower()
    if re.search(r"in memoriam|deceased|in memory", t + " " + sec, re.I):
        return "deceased"
    if re.search(r"\bemerit\w*|\bretired\b|^recall faculty", t, re.I) or (
        "emerit" in sec and not re.search("adjunct| and | / ", sec)
    ):
        return "retired"
    if re.search(r"\bformer (?:faculty|professor)|^former members?\b", t + " " + sec, re.I):
        return "departed"
    if re.search(r"\bincoming\b|\b(?:starting|beginning|joining|arriving)\b.{0,32}\b20\d{2}", t, re.I):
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
    if re.search("adjunct|affiliate|courtesy|joint|associated faculty|secondary faculty", s):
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
    portrait: str | None = None
    scholar_ids: list[str] = field(default_factory=list)
    join_links: list = field(default_factory=list)
    home_links: list = field(default_factory=list)
    pids: list = field(default_factory=list)
    current: str = ""
    end: str = ""
    end_reason: str = ""
    pending: str = ""


def research_topics(node):
    topics = []
    for header in node.xpath(".//h2|.//h3|.//h4|.//dt"):
        if not re.fullmatch(
            r"research (?:areas|interests|topics|specialties)[: ]*", clean(" ".join(header.itertext())), re.I
        ):
            continue
        following = header.getnext()
        if following is None or following.tag not in ("ul", "ol", "dd", "p", "div", "section"):
            continue
        if following.xpath(".//h1|.//h2|.//h3|.//h4|.//dt"):
            continue
        for element in following.xpath(".//li|.//p[not(ancestor::li)]") or [following]:
            value = clean(" ".join(element.itertext()))
            if (
                2 <= len(value) <= 95
                and not re.search(r"https?://|[.!?]\s|view all|learn more", value, re.I)
                and value not in topics
            ):
                topics.append(value)
    return topics


def profile_portrait(node, url, names):
    keys = {normname(name) for name in names if name}
    for img in node.xpath(".//img[@alt]"):
        label = re.sub(r"^(?:headshot|portrait|photo(?:graph)?|image)\s+of\s+", "", clean(img.get("alt")), flags=re.I)
        if normname(label) in keys:
            portrait = image_url(img, url)
            if portrait and urlsplit(portrait).scheme == "https":
                return portrait
    return None


def inspect_page(body, url, names, school, linked=False):
    result = Profile()
    if not body or not body.lstrip().startswith(b"<"):
        return result
    try:
        doc = lh.fromstring(body, parser=lh.HTMLParser(encoding="utf-8", recover=True))
    except (ValueError, lh.etree.ParserError):
        return result
    for e in doc.xpath('//nav|//script|//style|//footer|//noscript|//aside|//header//nav|//*[@role="navigation"]'):
        e.drop_tree()
    node = (doc.xpath("//main|//article") or [doc])[0]
    heading = [clean(" ".join(e.itertext())) for e in doc.xpath("//title|//h1|//h2")[:15]]
    intro = clean(" ".join(node.itertext()))[:1250]
    first = " ".join(heading[:7])
    norms = [normname(n) for n in names if n]

    def name_in(s):
        key = norm(s)
        return any(len(n) >= 4 and n in key for n in norms)

    result.named = name_in(first) or (name_in(intro[:650]) and len([h for h in heading if name_in(h)]) > 0)
    if not result.named and not linked:
        return result
    result.headings = heading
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
        paragraphs.extend(x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", intro) if 10 < len(x) < 650)
    result.passages = paragraphs
    if result.named:
        result.topics = research_topics(node)
    result.identity_confirmed = result.named and any(headings_match(doc, name) for name in names if name)
    if result.identity_confirmed:
        result.portrait = profile_portrait(node, url, names)

    for a in node.xpath(".//a[@href]"):
        href = weburl(url, a.get("href"))
        label = clean(" ".join(a.itertext()))
        if not href:
            continue
        if result.identity_confirmed and (uid := profile_id(href)):
            label_parts = [label, a.get("title", ""), a.get("aria-label", ""), *a.xpath(".//img/@alt")]
            if a.get("itemprop") == "sameAs" or re.search(r"\bscholar\b", " ".join(label_parts), re.I):
                result.scholar_ids.append(uid)
        m = re.fullmatch(r"/(?:pers/hd/[^/]+/|pid/)([\w./-]+?)(?:\.html|\.xml|\.bib)?/?", urlsplit(href).path)
        if (
            urlsplit(href).hostname in ("dblp.org", "dblp.uni-trier.de")
            and "/pid/" in href
            and m
            and re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", m[1])
        ):
            if "dblp" in label.lower() or href in label or len(label) < 4:
                result.pids.append(m[1])
        if re.fullmatch(
            r"(?:personal (?:home ?page|website|webpage)|my (?:website|homepage)|homepage|personal site)",
            label,
            re.I,
        ) or (result.identity_confirmed and own_domain(url, school) and label.casefold() == "website"):
            result.home_links.append(href)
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
            result.end_reason = "retired" if "retired" in departure[1].lower() else "departed"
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
            and re.search(
                r"\b(?:incoming (?:[a-z]+ ){0,3}professor|(?:I|my (?:lab|group)) (?:will (?:be )?|am |is )(?:join(?:ing)?|mov(?:e|ing) to)\b)",
                line,
                re.I,
            )
            and (name_in(line[:100]) or re.search(r"\b(?:I|my (?:lab|group))\b", line, re.I) or len(line) < 110)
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
                re.search(r"\bI(?: am|[’\']m) (?:currently )?(?:an? |the )?[^.;]{0,90}\bprofessor\b", line, re.I)
                or (
                    name_in(line[:105])
                    and re.search(r"\bis (?:currently )?(?:an? |the )?[^.;]{0,65}\bprofessor", line, re.I)
                )
                or (own_domain(url, school) and len(line) < 188 and re.search("professor", line, re.I))
            ):
                result.current = line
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
                and not re.search(r"\b(?:is|was|won|award|of the year|at (?:another|the university))\b", h, re.I)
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
    return (None if mod in ("up to", "at most") else lower, None if mod == "at least" else upper)


def parse_notices(profile, url, year, date):
    verified = []
    leads = []
    for para in profile.passages:
        sentences = re.split(r"(?<=[!?])\s+|(?<=[a-z0-9)])\.\s+(?=[A-Z])", para)
        for raw in sentences:
            line = clean(raw)
            if not 14 <= len(line) <= 620:
                continue
            ds = [d for d, p in DEGREES.items() if re.search(p, line, re.I)]
            if len(ds) > 1 and "graduate_unspecified" in ds:
                ds.remove("graduate_unspecified")
            neg = bool(re.search(NEG, line, re.I))
            action = bool(re.search(r"\b" + AVAIL, line, re.I))
            tm = TERM.findall(line)
            if not ds or not (action or neg):
                continue
            if re.search(r"\b(?:predoctoral|postdoctoral|postdoc)\b", line, re.I) and not re.search(
                r"\b(?:Ph\.?D\.?|doctoral|masters?|M\.?S\.?)\s+(?:student|position|opening|candidate)", line, re.I
            ):
                continue
            if re.search(
                r"(?i)\b(?:our graduate program|the department|my colleague|my former|we (?:recruited|admitted)|students who are looking for)\b",
                line,
            ):
                continue
            future = bool(
                re.search(
                    r"\b(?:I|we)\s+(?:(?:am|are|will|plan to|intend to|have|do)\s+)?(?:currently\s+|actively\s+|also\s+|always\s+|be\s+)*"
                    + AVAIL
                    + r"|\b(?:I'm|I’m|we're|we’re)\s+(?:currently\s+|actively\s+|also\s+)*"
                    + AVAIL
                    + r"|\b(?:my|our) (?:group|lab) (?:is|will be)\s+"
                    + AVAIL,
                    line,
                    re.I,
                )
            )
            matches = {(int(y or y2), (term or term2).capitalize()) for term, y, y2, term2 in tm}
            if not matches:
                school_year = re.search(r"\b(?:for (?:the )?)?(20\d{2}) academic year\b", line, re.I)
                if school_year:
                    matches.add((int(school_year[1]), "Academic year"))
            ambiguous = bool(
                re.search(
                    r"\b(?:if funding|might|unsure|may or may not|depending|undergraduate admissions)\b",
                    line,
                    re.I,
                )
            )
            # Only publish statements made by the owner with a unique, explicit intake term.
            explicit_neg = neg and bool(
                re.search(
                    r"\b(?:I|we|my (?:lab|group)|our (?:lab|group))(?:(?: am| are| have| is| currently| still| will| do| can| be|[’']m|[’']re)\s*|\s+){1,4}(?:"
                    + NEG
                    + r")",
                    line,
                    re.I,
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
                        status="not_recruiting" if neg else "considering" if lo == 0 else "looking",
                        planned_min=lo,
                        planned_max=hi,
                        source=url,
                        note=line,
                        source_excerpt=line,
                        term_label=f"{term} {y}",
                        observed_at=date,
                        method="dated_first_party_statement",
                    )
                )
    return verified, leads
