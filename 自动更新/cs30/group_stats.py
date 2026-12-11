"""Extract group-published demographic aggregates with explicit periods and evidence."""

import re

from .net import clean

YEARS = r"(?:19|20)\d{2}"
ASIAN = re.compile(r"\bAsian\b(?![- ](?:American|Pacific|international))", re.I)
SCOPE = re.compile(
    r"\b(?:our|this|my|the [\w-]+) (?:research )?(?:lab(?:oratory)?|group|team)\b|\blab demographics\b", re.I
)
SELF = re.compile(r"self[- ]?(?:report(?:ed|ing)?|identif(?:y|ies|ied|ication))", re.I)
INT = re.compile(r"(?:0|[1-9][0-9]{0,4})$")


def text(n):
    return clean(n.text_content()) if n is not None else ""


def group_stats(root, url, day):
    observations = []

    def record(kind, year, count, total, quote):
        if year > int(day[:4]) or year < 1900 or count < 0 or (total is not None and total < count):
            return
        observations.append(
            dict(metric=kind, year=year, count=count, total=total, source=url, quote=quote, observed_at=day)
        )

    for table in root.xpath(".//table"):
        rows = table.xpath("./tr|./thead/tr|./tbody/tr")
        if len(rows) < 2:
            continue
        heads = [text(v) for v in rows[0].xpath("./th|./td")]
        caption = text(next(iter(table.xpath("./caption")), None))
        prev = table.xpath("preceding-sibling::*[1][self::p or self::h2 or self::h3 or self::h4]")
        context = " ".join([text(prev[0])[:350] if prev else "", caption, *heads])
        if not SCOPE.search(context) or not SELF.search(context) or not ASIAN.search(context):
            continue

        def index(pat):
            return next((i for i, h in enumerate(heads) if re.fullmatch(pat, h, re.I)), None)

        yi = index("year|calendar year|as of year")
        if yi is None:
            continue
        label = r"(?:self[- ](?:identified|reported) )?Asian (?:graduate )?students?"
        students = index(label + "(?: count)?")
        papers = index(
            r"(?:distinct |unique )?(?:papers|publications) (?:with (?:at least one |an? )?|(?:co-)?authored by )"
            + label
            + r"(?: (?:co-)?authors?)?"
        )
        for row in rows[1:]:
            cells = [text(c) for c in row.xpath("./th|./td")]
            if len(cells) != len(heads) or not re.fullmatch(YEARS, cells[yi]):
                continue
            for metric, idx, den in (
                ("students", students, index(r"(?:all|total) (?:graduate )?students")),
                ("papers", papers, index(r"(?:all|total) (?:group |lab )?(?:papers|publications)")),
            ):
                if idx is None or not INT.fullmatch(cells[idx]):
                    continue
                total = int(cells[den]) if den is not None and INT.fullmatch(cells[den]) else None
                record(metric, int(cells[yi]), int(cells[idx]), total, clean(context + " | " + " | ".join(cells)))
    for el in root.xpath(".//p|.//li[not(.//li)]"):
        q = text(el)
        if len(q) > 520 or not SELF.search(q) or not SCOPE.search(q) or not ASIAN.search(q):
            continue
        years = set(re.findall(r"\b" + YEARS + r"\b", q))
        if len(years) != 1:
            continue
        year = int(next(iter(years)))
        m = re.search(
            r"\b(\d+) of (?:our |the )?(\d+) (?:graduate |PhD )?students (?:in (?:our|this|my) (?:lab|group) )?self[- ]identif(?:ied|y) as Asian\b(?![- ](?:American|Pacific))",
            q,
            re.I,
        )
        if m:
            record("students", year, int(m[1]), int(m[2]), q)
        m = re.search(
            r"self[- ](?:identified|reported) Asian students (?:in (?:our|this|my) (?:lab|group) )?(?:co[- ]?authored|authored) (\d+)(?: of (?:our |the )?(\d+))? (?:distinct |unique )?(?:papers|publications)\b",
            q,
            re.I,
        )
        if m:
            record("papers", year, int(m[1]), int(m[2]) if m[2] else None, q)
    return observations


def apply_stats(group, observations, day):
    old = group.get("demographic_observations", [])
    mapping = {(o["metric"], o["year"], o["source"], o["quote"]): o for o in old}
    # Keep dated observations but supersede this source's old values if it publishes a revision.
    updated = {(o["metric"], o["year"], o["source"]) for o in observations}
    mapping = {k: v for k, v in mapping.items() if k[:3] not in updated}
    mapping.update({(o["metric"], o["year"], o["source"], o["quote"]): o for o in observations})
    values = sorted(mapping.values(), key=lambda o: (o["year"], o["metric"], o["source"], o["quote"]))
    group["demographic_observations"] = values

    def consensus(metric, y):
        records = [o for o in values if o["metric"] == metric and o["year"] == y]
        if not records:
            return None
        counts = {o["count"] for o in records}
        totals = {o["total"] for o in records if o.get("total") is not None}
        if len(counts) != 1 or len(totals) > 1:
            return {"status": "conflicting_sources", "sources": sorted({o["source"] for o in records}), "year": y}
        return dict(
            count=next(iter(counts)),
            total=next(iter(totals), None),
            year=y,
            sources=sorted({o["source"] for o in records}),
            last_observed=max(o["observed_at"] for o in records),
            status="published_aggregate",
        )

    year = int(day[:4])
    last = max((o["year"] for o in values if o["metric"] == "students"), default=None)
    group["asian_student_headcount"] = consensus("students", last) if last else None
    group["asian_student_papers_by_year"] = {str(y): consensus("papers", y) for y in range(year - 4, year + 1)}
    if values:
        n = group["asian_student_headcount"]
        group["asian_student_share"] = n["count"] / n["total"] if n and n.get("total") else None
        group["asian_student_authorship_share"] = {
            y: r["count"] / r["total"]
            for y, r in group["asian_student_papers_by_year"].items()
            if r and r.get("total")
        } or None
        group["demographics_source"] = sorted({o["source"] for o in values})
