"""Work families and edition evidence. A shared title alone is never a cross-author link."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from html import unescape

ARTICLE_NUMBER = re.compile(r"\s+(?:MHCI|CSCW|IMWUT|CHI|PACM)[0-9]{2,5}$")
VERSION = re.compile(
    r"\s*[\[(](?:arxiv preprint|preprint|extended version|author['’]s version|full version|camera[- ]ready|accepted manuscript|v[1-9]\d?)[\])]\s*\.?$",
    re.I,
)
PREPRINT = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.|biorxiv\.org/|medrxiv\.org/|10\.1101/|preprints\.org/)",
    re.I,
)
ARXIV_ID = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)(\d{4}\.\d{4,5})(?:v\d+)?", re.I
)
EXCLUDE = re.compile(
    r"\b(?:correction|erratum|comment on|response to|supplementary material|withdrawal|retraction|preface|editorial|front matter|invited talk)\b",
    re.I,
)


def normalize(value):
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", unescape(value or "")).casefold()
        if c.isalnum()
    )


def title_for_match(t):
    return normalize(VERSION.sub("", t))


def byline_key(n):
    n = re.sub(r" \d{4}$", "", n or "")
    if n.count(",") == 1:
        n = " ".join(reversed(n.split(",")))
    parts = n.split()
    if len(parts) < 2:
        return ""
    if len(normalize(parts[0])) < 2:
        return ""
    return normalize(parts[0]) + ":" + normalize(parts[-1])


def is_preprint(w):
    return bool(
        PREPRINT.search(w.get("url") or "") or PREPRINT.search(w.get("doi") or "")
    )


def arxiv(w):
    for t in (w.get("url"), w.get("doi"), w["proof"].get("arxiv")):
        if not t:
            continue
        m = ARXIV_ID.search(str(t)) or re.fullmatch(
            r"(\d{4}\.\d{4,5})(?:v\d+)?", str(t)
        )
        if m:
            return m[1]


def compatible_titles(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) < 16:
        return False
    if min(len(a), len(b)) >= 23 and (a.startswith(b) or b.startswith(a)):
        return True
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.89


def families(data):
    """Link stable IDs before title joins, rejecting contradictory bridges atomically.

    Within a faculty record, differing published DOIs need close dates, a
    long exact title, and a matching author team or an explicit version link.
    Separate source proofs survive even when several versions are grouped.
    """
    parent = list(range(len(data)))
    titles = [title_for_match(w["title"]) for _, w in data]
    published = defaultdict(set)
    authors = defaultdict(set)
    ids = {}
    skip = set()
    stats = Counter()
    why = defaultdict(set)

    def find(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def merge(i, j, reason):
        a, b = sorted((find(i), find(j)))
        if a == b:
            return
        parent[b] = a
        for index in (published, authors, why):
            if b in index:
                index[a].update(index.pop(b))
        if reason:
            why[a].add(reason)
            stats[reason] += 1

    for i, (rid, w) in enumerate(data):
        proof = w["proof"]
        source = proof["source"]
        keys = []
        if w.get("dblp_key"):
            keys.append(("dblp", w["dblp_key"]))
        if w.get("doi"):
            keys.append(("doi", w["doi"]))
        if source == "homepage":
            keys.append(("paper_link", w["url"], titles[i], w["year"]))
        if source in ("openalex", "semantic_scholar"):
            keys.append(("provider", proof["url"]))
        if code := arxiv(w):
            keys.append(("arxiv", code))
        existing = [ids[k] for k in keys if k in ids]
        if any(not compatible_titles(titles[i], titles[j]) for j in existing):
            # Do not bind a second key from a rejected row (e.g. a bad
            # personal PDF or a Semantic Scholar entry with conflicting IDs).
            skip.add(i)
            stats[source + "_title_conflict"] += 1
            continue
        if w["kind"] == "published" and w.get("doi") and not is_preprint(w):
            published[i].add(w["doi"])
        if w.get("byline"):
            authors[i].update(k for name in w["byline"] if (k := byline_key(name)))
        for j in existing:
            merge(i, j, "same_identifier")
        for k in keys:
            ids.setdefault(k, i)

    # Evaluate a different pair of formal IDs using their own author lists.
    # Don't let a paper with no DOI or a third paper create a transitive bridge.
    original_authors = {k: frozenset(v) for k, v in authors.items()}
    origin = [find(i) for i in range(len(data))]
    buckets = defaultdict(list)
    for i, (rid, w) in enumerate(data):
        if i in skip or len(titles[i]) < 18 or EXCLUDE.search(w["title"]):
            continue
        bucket = buckets[(rid, titles[i])]
        for j in bucket:
            if find(i) == find(j):
                continue
            v = data[j][1]
            distance = abs(w["year"] - v["year"])
            left = original_authors.get(origin[i], frozenset())
            right = original_authors.get(origin[j], frozenset())
            mutual = len(left & right)
            if len(left) > 1 and len(right) > 1 and mutual < 2:
                continue
            formal = bool(published.get(find(i)) and published.get(find(j)))
            if formal:
                if (
                    distance > 2
                    or len(titles[i]) < 27
                    or mutual < 2
                    or mutual / max(len(left), len(right)) < 0.66
                    or len(left) > 35
                    or len(right) > 35
                ):
                    stats["different_dois_kept"] += 1
                    continue
                # The original records on both sides must have formal evidence.
                if any(
                    data[k][1]["kind"] != "published"
                    or is_preprint(data[k][1])
                    or not data[k][1].get("doi")
                    for k in (i, j)
                ):
                    continue
                merge(i, j, "published_editions")
            elif distance <= 1:
                merge(i, j, "same_title_year")
            elif (
                distance <= 4
                and len(titles[i]) >= 32
                and (
                    is_preprint(w)
                    or is_preprint(v)
                    or "preprint" in (w["kind"], v["kind"])
                )
                and (distance <= 3 or mutual >= 2)
            ):
                merge(i, j, "longer_preprint_interval")
        bucket.append(i)

    # Very small punctuation/markup changes are handled above. For real
    # title edits require a long shared block, two authors, and a preprint.
    blocks = defaultdict(list)
    for i, (rid, w) in enumerate(data):
        if i in skip or len(titles[i]) < 40 or EXCLUDE.search(w["title"]):
            continue
        for anchor in ("p" + titles[i][:23], "s" + titles[i][-23:]):
            group = blocks[(rid, anchor)]
            for j in group[-12:]:
                if find(i) == find(j) or titles[i] == titles[j]:
                    continue
                v = data[j][1]
                if abs(w["year"] - v["year"]) > 3 or not (
                    is_preprint(w)
                    or is_preprint(v)
                    or "preprint" in (w["kind"], v["kind"])
                ):
                    continue
                if published.get(find(i)) and published.get(find(j)):
                    continue
                a, b = (
                    original_authors.get(origin[i], set()),
                    original_authors.get(origin[j], set()),
                )
                if len(a & b) < 2 or len(a & b) / max(len(a), len(b)) < 0.75:
                    continue
                if (
                    SequenceMatcher(None, titles[i], titles[j], autojunk=False).ratio()
                    >= 0.955
                ):
                    merge(i, j, "preprint_title_variant")
            group.append(i)
    return [find(i) for i in range(len(data))], skip, stats, why


def canonicalize(w):
    if ARTICLE_NUMBER.search(w["title"]) and (
        re.search(
            r"(?:ACM|human.computer|hum\.? comput|HCI)", w.get("venue") or "", re.I
        )
        or (w.get("doi") or "").startswith("10.1145/")
    ):
        w["proof"] = dict(w["proof"], original_title=w["title"])
        w["title"] = ARTICLE_NUMBER.sub("", w["title"])
    return w
