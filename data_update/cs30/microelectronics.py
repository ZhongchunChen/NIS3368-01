"""Evidence for microelectronics. Broad EE/ECE membership is not a field label."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from .evidence import names_for, normname, own_domain
from .net import clean, soup, txt
from .profile_fields import same_name
from .publications import norm_title

# Topic codes and stable labels are exported together for downstream filtering.
LABELS = {
    "analog": "模拟、混合信号与射频集成电路",
    "digital": "数字集成电路与芯片架构",
    "eda": "EDA 与芯片验证",
    "devices": "半导体器件与晶体管",
    "process": "微纳制造与先进封装",
    "memory": "存储器与存算一体",
    "power": "功率半导体与电源芯片",
    "photonics": "硅光与集成光电子",
    "mems": "MEMS 与微型传感器",
    "ic": "集成电路与微电子综合",
}
CORE = {
    "analog": r"\b(?:analog|mixed[ -]signal|rf|radio[ -]frequency|millimeter[ -]wave|mm[ -]?wave|terahertz|wireless|biomedical|power management|high[ -]speed|low[ -]noise|data converter)(?:\s+[\w-]+){0,4}\s+(?:integrated circuits?|circuits?|ICs?|CMOS|transceivers?|front[ -]ends?)\b|\b(?:RFICs?|MMICs?|PLLs?|LC oscillators?|ring oscillators?|SAR ADCs?|frequency synthesizers?|PAM-?4 transceivers?|(?:analog|RF) (?:electronics|receivers?|transceivers?)|analog[ -]to[ -]digital converters?|digital[ -]to[ -]analog converters?|analog IC design|CMOS imagers?|phase[ -]locked loops?|low[ -]noise amplifiers?|SerDes)\b",
    "digital": r"\b(?:VLSI|ASICs?|FPGA[s-]?|system[s]?[ -]on[ -](?:a[ -])?chip[s]?|networks?[ -]on[ -]chip|digital (?:integrated )?circuits?|chip(?:let)? (?:design|architecture|multiprocessor)|reconfigurable (?:hardware|computing)|hardware accelerators?|AI chips?|AI accelerators?|low[ -]power (?:digital|chip|IC|processor)|domain[ -]specific (?:hardware|accelerator|processor)s?)\b",
    "eda": r"\b(?:electronic design automation|computer[ -]aided design of (?:integrated circuits|VLSI)|electronic (?:system|circuit) design automation|design automation for (?:computer systems|circuits|integrated)|(?:VLSI|chip|circuit|hardware|logic|IC) (?:design automation|synthesis|verification|physical design|testing|test)|high[ -]level synthesis|design for (?:testability|manufacturability)|placement and routing|physical design automation|logic optimization|RTL (?:design|verification|generation)|formal hardware verification|hardware (?:security|trojans?)|EDA (?:tools|algorithms|flows?))\b",
    "devices": r"\b(?:nano[ -]?electronics?|nano[ -]?electronic devices?|semiconductor (?:devices?|physics|electronics|technology|technologies|heterostructures?|interfaces?|materials?|processing|fabrication|manufacturing|lasers?|optoelectronics)|(?:compound|organic|oxide|2D|two[ -]dimensional|wide[ -]bandgap|III[ -]?V|ultrawide bandgap) semiconductors?|transistors?|FinFETs?|MOSFETs?|TFETs?|HEMTs?|HBTs?|GAAFETs?|MOS devices?|(?:nanoscale|semiconductor) electronic devices?|beyond CMOS|CMOS (?:devices?|transistors?|processes?)|(?:electron|solid[ -]state|power|logic|tunneling|spintronic|electronic and photonic|optoelectronic) devices?|semiconducting (?:films|materials|polymers)|device physics|electron devices|spintronics)\b",
    "process": r"\b(?:microfabrication|nanofabrication|micro[ -]and nano[ -]?fabrication|photolithography|nanolithography|electron[ -]beam lithography|EUV lithography|semiconductor (?:fabrication|processing|manufacturing|process|metrology)|(?:advanced|electronic|electronics|microelectronic|semiconductor|integrated circuit|chip|wafer[ -]level) packaging|wafer (?:bonding|fabrication)|through[ -]silicon vias?|interposers?|hybrid bonding|chiplets?|3[ -]?D (?:integration|integrated circuits?|ICs?|stacking)|heterogeneous integration|atomic layer deposition|thin[ -]film deposition|molecular beam epitaxy)\b",
    "memory": r"\b(?:RRAM|ReRAM|MRAM|FeRAM|FeFETs?|memrist\w*|SRAM|DRAM|NAND flash|memory (?:chips?|devices?|arrays?|circuits?)|(?:resistive|phase[ -]change|ferroelectric|emerging|non[ -]?volatile|flash|spintronic) memor(?:y|ies)|(?:comput(?:e|ing)|processing)[ -]in[ -]memory|in[ -]memory (?:computing|accelerators?)|neuromorphic (?:circuits?|hardware|chips?|devices?))\b",
    "power": r"\b(?:power (?:semiconductors?|integrated circuits?|transistors?|ICs?|devices?)|(?:GaN|SiC|gallium nitride|silicon carbide|wide[ -]?bandgap)(?:\s+[\w-]+){0,3} (?:electronics|devices?|transistors?|diodes?|HEMTs?|FETs?|rectifiers?|converters?|power)|power management (?:ICs?|circuits?)|integrated (?:voltage regulators?|power converters?)|PMICs?)\b",
    "photonics": r"\b(?:silicon photonics?|silicon[ -]photonics?|integrated (?:photonics?|optics|optoelectronics)|photonic (?:integrated circuits?|chips?|integrated systems?)|optoelectronic integrated circuits?|electronic[ -]photonic integration|on[ -]chip (?:lasers?|photonics?|optical|optics)|(?:InP|silicon nitride|CMOS) photonics?)\b",
    "mems": r"\b(?:MEMS|NEMS|microelectromechanical|micro[ -]electro[ -]mechanical|nanoelectromechanical|micro[ -]?machin(?:ing|ed)|CMOS (?:biosensors?|sensors?)|microfabricated sensors?|CMOS[ -]MEMS)\b",
    "ic": r"\b(?:micro[ -]?electronics?|microelectronic (?:devices?|circuits?|systems?|design|engineering)|integrated circuits?|integrated electronic systems?|integrated microsystems?|(?:IC|circuit) (?:design|designs|designer)|analog and digital circuits|silicon (?:chips?|ICs?)|CMOS|integrated circuit technology)\b",
}
RELATED = {
    "材料与器件交叉": r"\b(?:electronic devices?|nanotechnology|circuits$|nanoscale materials, devices|electronic, magnetic, optical and quantum materials and devices|semiconductors?|photovoltaic devices?|two[ -]dimensional materials|2D materials|quantum devices?|GaN|silicon carbide|III[ –-]V|thin films?|nano[ -]?devices|physical electronics|electronic materials)\b",
    "电路与系统交叉": r"\b(?:circuits and electronic systems|circuits? (?:and|&) (?:embedded )?systems|circuits and electronics|power electronics|wireless transceiver|integrated sensors?|analog electronics|digital system design|microwave circuits?|bioelectronics|low power electronics|nanoscale devices|solid[ -]state electronics)\b",
    "芯片计算交叉": r"\b(?:computer architecture|embedded systems|hardware[ -]software co[ -]?design|architecture for (?:AI|machine learning)|neuromorphic computing|machine learning (?:hardware|accelerators?)|accelerator architectures?)\b",
    "光电交叉": r"\b(?:optoelectronics|optoelectronic|nanophotonic\w*|photonic devices?|quantum photonics|laser diodes?)\b",
}
RULES = {k: re.compile(p, re.IGNORECASE) for k, p in CORE.items()}
NEAR = {k: re.compile(p, re.IGNORECASE) for k, p in RELATED.items()}
UMBRELLA = re.compile(
    r"^(?:Microelectronics and (?:Nanotechnology|photonics)|Electronic, Magnetic, Optical and Quantum Materials and Devices|Nanoscale Materials, Devices, and Systems|Applied Physics[- ]+Electronic Devices & Materials|Physical Electronics(?: \(PHY\)|, Devices, and Plasma Science)|Electronic Circuits & Systems(?: \(Impacted\))?|Circuits and Electronic Systems|New Materials, Nanofabrication, and Devices|Solid State, Electronics, Optoelectronics and MEMs|Cyber-Physical Systems and Design Automation.*)$",
    re.IGNORECASE,
)
NOISE = re.compile(
    r"\b(?:Distinguished Lecturer|Fellow of|Editor.in.Chief|associate editor|committee|awards?|prize|served as|founded in|honorary|keynote|in memoriam|teaches|teaching|received (?:his|her|a|the)|former (?:student|member)|past projects?|semiconductor education|power systems? for semiconductor|manufacturing facilities|courses? (?:on|in)|student opportunities)\b|journal of solid.state circuits|transactions on|IEEE fellow",
    re.IGNORECASE,
)
FOCUS = re.compile(
    r"\b(?:research|interests?|works? (?:on|in|at the intersection)|designs?|develops?|focuses? on|studies|speciali[sz]\w+|expertise|investigates?|pioneere?d|his group|her group|our group|my group|our lab)\b",
    re.IGNORECASE,
)

CONTEXT_ONLY = re.compile(
    r"\b(?:prior to joining|before joining|worked (?:as|at|in|for)|was a (?:senior|visiting)|held internship|(?:co[ -]?)?founded|was acquired|has authored|member of the technical staff|(?:he|she) joined|formerly|taught|from (?:19|20)\d{2}[- ]|(?:quantum|microfluidic|gene|biological|neural) circuit (?:design|synthesis)|introduction to the special issue|guest editorial|using (?:a |an )?(?:thin[ -]film[ -])?transistor|using (?:an? )?FPGA (?:board|platform) for)\b",
    re.IGNORECASE,
)


def normalized(t):
    return clean(
        unicodedata.normalize("NFKC", t).translate(
            str.maketrans({c: "-" for c in "‑‐–—−"})
        )
    )


def hits(t):
    t = normalized(t)
    if re.search(
        r"\b(?:my classes|this class|course focuses|students learn|lab course|course project|instructional lab|hands-on lab|education in|laboratory course)\b",
        t,
        re.IGNORECASE,
    ):
        return {}
    if UMBRELLA.fullmatch(t) or NOISE.search(t) or CONTEXT_ONLY.search(t):
        return {}
    matched = {k: m[0] for k, pat in RULES.items() if (m := pat.search(t))}
    if len(matched) > 1:
        matched.pop("ic", None)
    return matched


def split_text(s):
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])|\s*[•·]\s+", normalized(s)):
        if len(part) < 4:
            continue
        if len(part) > 640:
            for seg in re.split(r";\s+", part):
                if 4 <= len(seg) <= 640:
                    yield seg
        else:
            yield part


def fragments(k, s):
    """Only authored research text; never the department menus, courses, or news."""
    main = s.select_one("main, div#main-content, article.entry-content") or s
    for node in main.select(
        "script,style,nav,footer,.related-news,.pager,.view-news,.related-articles"
    ):
        node.decompose()
    selectors = {
        "princeton": ".expertise",
        "purdue": "p.profile-research",
        "gatech": ".field--name-field-person-research,.field--name-field-person-tig .field__item",
        "utexas": ".field--name-field-research-areas .field__item,.research-interests .field__item",
        "ucsd": ".faculty_profile_name ~ div.font-weight-bold, .mt-5.font-weight-bold",
        "mit": ".research-areas a",
    }
    for el in main.select(selectors.get(k, '[itemprop="researchInterest"]')):
        yield from split_text(txt(el))
    for e in main.select(
        ".field--name-field-research-interests, .field-name-field-research-interests, .research-interests, .bio-research, .profile-research-interests"
    ):
        if len(txt(e)) <= 800:
            yield from split_text(txt(e))
    for para in main.select("p")[:55]:
        if para.find_parent(["li", "blockquote", "footer", "nav"]):
            continue
        for sentence in split_text(txt(para)):
            if not re.search(
                r"\b(?:research (?:interests?|efforts?|focus(?:es)?|program|areas?|group|spans|includes?|explores?|centers?|concentrates?)|(?:my|our|her|his) research|(?:we|my lab|our group) (?:design|develop|build|study|investigate))\b",
                sentence,
                re.IGNORECASE,
            ):
                continue
            if re.search(
                r"\b(?:faculty positions?|department|admissions|research assistant|previously|from 19|seeking|professors?|chair of)\b",
                sentence,
                re.IGNORECASE,
            ):
                continue
            yield sentence
    if k == "illinois":
        for el in main.select(".directory-profile h2"):
            if txt(el) == "For More Information" and (
                links := el.find_next_sibling("ul")
            ):
                for a in links.select("a"):
                    if re.search(r"\b(lab(?:oratory)?|group)\b", txt(a), re.IGNORECASE):
                        yield txt(a)
    for title in main.select("h2,h3,h4,h5,strong"):
        if not re.fullmatch(
            r"(?:Areas of Interest|Research Interests|Research Areas|Current Research and Scholarly Interests|Research and Teaching Interests|Research Focus|Research Projects|Research|Research Expertise)\s*:? *",
            txt(title),
            re.IGNORECASE,
        ):
            continue
        if title.name == "strong" and title.parent.name in ("td", "p"):
            yield from split_text(txt(title.parent).removeprefix(txt(title)).strip())
        cur = title
        if title.name == "strong" and title.parent and title.parent.name == "p":
            cur = title.parent
        for sibling in cur.find_next_siblings(limit=7):
            if sibling.name in ("h1", "h2", "h3", "h4", "h5") or sibling.select_one(
                "h2,h3,h4,h5"
            ):
                break
            if sibling.name in ("p", "div", "ul", "ol", "section"):
                if (
                    sibling.name == "p"
                    and sibling.select_one("strong")
                    and len(txt(sibling)) < 80
                ):
                    break
                for e in sibling.select("li,p") or [sibling]:
                    if k == "uw" and e.name == "li" and e.find("a"):
                        continue
                    yield from split_text(txt(e))
    for p in main.select(
        ".field--name-body p,.person-section__content p, .js-accordion p, .faculty_profile_name ~ div p, .seas-people-profile p, .kt-inside-inner-col p"
    )[:25]:
        if p.find_parent(class_="person-section--teaching"):
            continue
        for line in split_text(txt(p)):
            if (
                FOCUS.search(line)
                and not re.search(r"\d\d:\d\d|courses? taught", line, re.IGNORECASE)
                and not re.search(r"^\s*(?:[A-Z]{2,}\s+)?\d{2,3}\b", line)
            ):
                yield line


def direct_evidence(p, cards, client, school):
    refs = []

    def keep(text, source, kind):
        if source and text:
            refs.append((normalized(text), source, kind))

    for card in cards:
        for v in card.get("fields", []):
            keep(v["value"], v["source"], "area")
        for t in card.get("topics") or []:
            keep(t, card["roster"], "directory")
        r = client.cached_ok(card.get("profile"))
        if not r or not own_domain(r.url, school):
            continue
        s = soup(r.body)
        # The roster URL may redirect to a different faculty member or a general department page.
        title = [
            txt(h)
            for h in s.select(
                "title,h1,h2,h3.faculty_profile_name, .seas-people-profile-name"
            )
            if 1 < len(txt(h)) < 165
        ]
        scoped = any(
            normname(n) in normname(h) or same_name(n, h)
            for n in names_for(p)
            if n and len(normname(n)) >= 5
            for h in title
        )
        if scoped:
            for v in fragments(p["school_key"], s):
                keep(v, r.url, "profile")
    for x in p["official_topics"]:
        for t in split_text(x["value"]):
            keep(t, x["source"], "topic")
    for x in p["research_statements"]:
        for t in split_text(x["quote"]):
            if FOCUS.search(t):
                keep(t, x["source"], "statement")
    for lab in p.get("laboratory_links", []):
        if not lab.get("investigator"):
            continue
        for page in lab.get("pages", []):
            if page["section"] == "research":
                for line in page.get("headings", []):
                    if not re.search(
                        r"\b(?:center|department|publications|past|previous|courses?|awards?)\b",
                        line,
                        re.IGNORECASE,
                    ):
                        keep(line, page["url"], "lab_topic")
    result = []
    done = set()
    for t, u, kind in refs:
        if not t or (t.casefold(), u) in done or len(t) > 660:
            continue
        done.add((t.casefold(), u))
        if NOISE.search(t):
            continue
        strong = hits(t)
        weak = [k for k, pat in NEAR.items() if pat.search(t)]
        if (
            not strong
            and re.search(
                r"\b(?:classes|courses?|instructional|education)\b", t, re.IGNORECASE
            )
            and any(p.search(t) for p in RULES.values())
        ):
            weak.append("课程线索，研究方向待核")
        if (
            not strong
            and CONTEXT_ONLY.search(t)
            and any(p.search(t) for p in RULES.values())
        ):
            weak.append("历史经历或应用场景")
        if UMBRELLA.fullmatch(t) and not weak:
            weak = ["材料与器件交叉"]
        if strong or weak:
            result.append(
                {
                    "kind": kind,
                    "source": u,
                    "excerpt": t,
                    "terms": strong,
                    "related": weak,
                }
            )
    return result


def decide(evidence, works):
    """A single paper, a broad area or a generic architecture tag cannot qualify on its own."""
    direct = defaultdict(list)
    by_topic = defaultdict(dict)
    related = set()
    papers = []
    for e in evidence:
        for tag in e["terms"]:
            direct[tag].append(e)
        related.update(e["related"])
    for w in works:
        terms = hits(w["title"])
        if not terms:
            continue
        item = {
            k: w.get(k) for k in ("title", "work_id", "kind", "year", "url", "venue")
        }
        item["terms"] = terms
        papers.append(item)
        for tag in terms:
            key = norm_title(w["title"])
            if key and (key not in by_topic[tag] or w["kind"] == "published"):
                by_topic[tag][key] = item
    sustained = {
        k
        for k, items in by_topic.items()
        if len(items) >= 2 and any(w["kind"] == "published" for w in items.values())
    }
    supported = set(direct) | sustained
    active = sorted(
        supported,
        key=lambda t: (
            -(t in direct and t in sustained),
            -bool(direct.get(t)),
            -len(by_topic[t]),
            t,
        ),
    )
    if "ic" in active and set(active) & {"analog", "digital", "eda"}:
        active.remove("ic")
    if direct and sustained.intersection(direct):
        tier = "both"
    elif (
        direct
        and not sustained
        and all(
            e["kind"] in ("area", "lab_topic")
            or (
                e["kind"] in ("directory", "topic", "profile")
                and len(e["excerpt"].split()) <= 7
                and not re.search(r"[,;:]|\binterests?\b", e["excerpt"], re.IGNORECASE)
            )
            for e in evidence
            if e["terms"]
        )
    ):
        # A faculty member can appear in an IC group's directory even when
        # their own description concentrates on a very different field.
        tier = "label"
    elif direct:
        tier = "direct"
    elif sustained:
        tier = "papers"
    elif related or papers:
        tier = "review"
    else:
        tier = "outside"
    return {
        "tier": tier,
        "tags": active,
        "related": sorted(related),
        "evidence": evidence,
        "topical_papers": papers,
        "topic_counts": {t: len(x) for t, x in by_topic.items()},
        "direct_tags": sorted(k for k, v in direct.items() if v),
        "paper_tags": sorted(sustained),
    }


def lab_topics(state, works, decisions):
    """Use a named lab's specific research heading only for candidates with existing leads."""
    for k, people in state["people"].items():
        groups = defaultdict(list)
        for w in works[k]:
            groups[w["faculty_id"]].append(w)
        for i, p in people.items():
            if decisions[i]["tier"] != "review" or decisions[i].get("role_review"):
                continue
            ev = list(decisions[i]["evidence"])
            for lab in p.get("laboratory_links", []):
                for line in lab.get("named_headings", []):
                    if terms := hits(line):
                        ev.append(
                            {
                                "kind": "lab",
                                "source": lab["url"],
                                "excerpt": line,
                                "terms": terms,
                                "related": [],
                            }
                        )
            if len(ev) > len(decisions[i]["evidence"]):
                decisions[i] = decide(ev, groups[i])


def review_role(p, decision):
    """Chair Emeritus Professor is ambiguous without a separate current appointment."""
    title = p["title"]["value"] or ""
    if decision["tier"] != "outside" and re.search(
        r"\bemerit(?:a|us)\s+professor\b", title, re.IGNORECASE
    ):
        decision["role_review"] = True
        decision["tier"] = "review"
        decision["related"] = ["名誉教授任职待核", *decision["related"]]
    return decision


def classify(state, works, client, schools):
    result = {}
    for k, people in state["people"].items():
        roster = state["rosters"][k]
        grouped = defaultdict(list)
        for w in works[k]:
            grouped[w["faculty_id"]].append(w)
        for i, p in people.items():
            names = {normname(n) for n in names_for(p)}
            cards = [c for c in roster if normname(c["name"]) in names]
            if len(cards) > 1:
                cards = [
                    c
                    for c in cards
                    if c["profile"] in {p["official_profile"], *p["person_pages_read"]}
                ]
            direct = direct_evidence(p, cards, client, schools[k])
            result[i] = review_role(p, decide(direct, grouped[i]))
    return result


def site_hints(pp, client):
    """Keep the exact final URL of an official link to detect duplicated campus listings."""
    from .link_review import canonical

    for g in pp.values():
        for p in g.values():
            refs = [
                p.get("official_profile"),
                p.get("personal_homepage"),
                *(p.get("refresh", {}).get("source_attempts") or {}),
            ]
            p["site_hints"] = [
                r.url
                for u in dict.fromkeys(refs)
                if u
                and (r := client.cached_ok(u))
                and canonical(r.url)[1]
                and not r.url.endswith(".pdf")
            ]


def resolve_labels(state, works, preliminary):
    """Re-evaluate short labels after publication screening. No transfers between namesakes."""
    from .identity import compatible, signature, variants
    from .micro_export import SELECT

    found = {}
    suspects = []
    for k, g in state["people"].items():
        grouped = defaultdict(list)
        for w in works[k]:
            grouped[w["faculty_id"]].append(w)
        for i, p in g.items():
            found[i] = review_role(p, decide(preliminary[i]["evidence"], grouped[i]))
    lab_topics(state, works, found)
    for k, g in state["people"].items():
        names = defaultdict(list)
        for i, p in g.items():
            if found[i]["tier"] not in SELECT:
                continue
            for v in variants(p["name"]):
                words = signature(v)
                if len(words) > 1:
                    names[words[0], words[-1]].append((i, v))
        for group in names.values():
            members = {i for i, _ in group}
            if len(members) != 2:
                continue
            a, b = sorted(members)
            if not any(compatible(u, v) for i, u in group for j, v in group if i != j):
                continue
            if set(g[a]["roster_sources"]) & set(g[b]["roster_sources"]):
                continue

            def priority(i, g=g):
                p = g[i]
                return (
                    found[i]["tier"] == "both",
                    found[i]["tier"] != "label",
                    bool(p.get("named_school_page")),
                    bool(p.get("official_profile")),
                    len(p["name"]),
                    i,
                )

            primary, other = sorted(members, key=priority, reverse=True)
            if found[other]["tier"] == "review":
                continue
            found[other].update(tier="review", possible_alias_of=primary)
            found[other]["related"].insert(0, "跨院系姓名变体待核")
            suspects.append(
                {
                    "school": k,
                    "primary": primary,
                    "candidate": other,
                    "reason": "same_school_name_variant",
                }
            )
        families = defaultdict(list)
        for i, p in g.items():
            if found[i]["tier"] in SELECT:
                parts = signature(p["name"])
                if parts:
                    families[parts[-1]].append(i)
        for ids in families.values():
            if len(ids) != 2:
                continue
            a, b = sorted(ids, key=lambda i: len(g[i]["name"]), reverse=True)
            if set(g[a]["roster_sources"]) & set(g[b]["roster_sources"]):
                continue
            shared = set(g[a].get("site_hints", [])) & set(g[b].get("site_hints", []))
            longer, shorter = [signature(g[i]["name"])[0] for i in (a, b)]
            short_alias = (
                len(shorter) >= 3
                and longer.startswith(shorter)
                and len(longer) > len(shorter)
            )
            if not shared and not short_alias:
                continue
            if g[b].get("paper_evidence", {}).get("total", 0) and not shared:
                continue
            found[b].update(tier="review", possible_alias_of=a)
            found[b]["related"].insert(0, "跨院系别名待核")
            suspects.append(
                {
                    "school": k,
                    "primary": a,
                    "candidate": b,
                    "shared_landing": sorted(shared),
                    "reason": "possible_alias",
                }
            )
    return found, suspects
