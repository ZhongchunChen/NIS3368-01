"""Collectors and parsers for CSRankings, OpenAlex, GRAS, and USN/QS CSV imports."""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

from database import import_rankings as ir

DATA_UPDATE_ROOT = Path(__file__).resolve().parent.parent

CSRANKINGS_AUTHOR_CSV_URL = (
    "https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/generated-author-info.csv"
)
OPENALEX_WORKS_API_URL = "https://api.openalex.org/works"
GRAS_ORIGIN = "https://www.shanghairanking.com"

# OpenAlex field/subfield/topic filters per Jiaoliu discipline.
OPENALEX_FILTERS = {
    "cs": "primary_topic.field.id:fields/17",
    "math": "primary_topic.field.id:fields/26",
    "microelectronics": "primary_topic.subfield.id:subfields/2208",
    "bio": "primary_topic.field.id:fields/13",
}


def default_fetch(url: str, *, timeout: int = 30, headers: dict[str, str] | None = None) -> bytes:
    parsed = urllib.parse.urlparse(url)
    ir.check(parsed.scheme == "https" and bool(parsed.netloc), f"only https URLs are allowed: {url!r}")
    req_headers = {"User-Agent": "Jiaoliu-Ranking-Updater/1.0 (https://github.com/ZhongchunChen/NIS3368-01)"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(20 * 1024 * 1024 + 1)
        ir.check(len(data) <= 20 * 1024 * 1024, "upstream ranking response exceeds 20 MiB")
        return data


BIO_EXTRA_SCHOOLS = {
    "ucsf": ("University of California, San Francisco", ["UCSF", "UC San Francisco"]),
    "rockefeller": ("The Rockefeller University", ["Rockefeller University"]),
    "ucdavis": ("University of California, Davis", ["UC Davis"]),
    "wustl": ("Washington University in St. Louis", ["WashU", "WUSTL"]),
    "boulder": ("University of Colorado Boulder", ["CU Boulder"]),
    "unc": ("University of North Carolina at Chapel Hill", ["UNC", "UNC Chapel Hill"]),
    "vanderbilt": ("Vanderbilt University", ["Vanderbilt"]),
    "uci": ("University of California, Irvine", ["UC Irvine", "UCI"]),
    "scripps": ("Scripps Research", ["The Scripps Research Institute"]),
    "cshl": ("Cold Spring Harbor Laboratory", ["CSHL"]),
    "utsw": ("UT Southwestern Medical Center", ["University of Texas Southwestern Medical Center", "UTSW"]),
    "msk": ("Memorial Sloan Kettering Cancer Center", ["MSKCC", "Gerstner Sloan Kettering"]),
    "bcm": ("Baylor College of Medicine", ["BCM"]),
}


def load_school_catalog(root: Path = DATA_UPDATE_ROOT) -> tuple[dict[str, dict], dict[str, str]]:
    """Build canonical school metadata and normalized-name aliases across all four disciplines."""
    schools: dict[str, dict] = {}
    aliases: dict[str, str] = {}
    for filename in ("school_sources.json", "microelectronics_sources.json"):
        path = root / filename
        if not path.is_file():
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        for key, meta in raw.items():
            if not isinstance(meta, dict):
                continue
            cid = ir.slugify_school(key)
            name = (meta.get("name") or key).strip()
            short = (meta.get("short") or "").strip()
            schools.setdefault(cid, {
                "canonical_school_id": cid,
                "canonical_name": name[:255],
                "ror_id": None,
                "country_code": "US",
            })
            aliases[ir.normalize_name(cid)] = cid
            aliases[ir.normalize_name(name)] = cid
            if short:
                aliases[ir.normalize_name(short)] = cid

    math_path = root / "math_pilot" / "sources.json"
    if math_path.is_file():
        math_schools = (json.loads(math_path.read_text(encoding="utf-8")).get("schools") or {})
        for key, meta in math_schools.items():
            if not isinstance(meta, dict):
                continue
            cid = ir.slugify_school(key)
            name = (meta.get("name") or key).strip()
            ror = meta.get("ror") or None
            entry = schools.setdefault(cid, {
                "canonical_school_id": cid,
                "canonical_name": name[:255],
                "ror_id": ror,
                "country_code": "US",
            })
            if ror and not entry.get("ror_id"):
                entry["ror_id"] = ror
            aliases[ir.normalize_name(cid)] = cid
            aliases[ir.normalize_name(name)] = cid

    for cid, (name, extra_names) in BIO_EXTRA_SCHOOLS.items():
        schools.setdefault(cid, {
            "canonical_school_id": cid,
            "canonical_name": name,
            "ror_id": None,
            "country_code": "US",
        })
        aliases[ir.normalize_name(cid)] = cid
        aliases[ir.normalize_name(name)] = cid
        for alias in extra_names:
            aliases[ir.normalize_name(alias)] = cid

    return schools, aliases


def _resolve_school(
    raw_name: str,
    known_schools: dict[str, dict],
    aliases: dict[str, str],
    *,
    only_known: bool = False,
) -> tuple[str, dict] | None:
    norm = ir.normalize_name(raw_name)
    if not norm:
        return None
    cid = aliases.get(norm)
    if cid is None:
        if only_known:
            return None
        cid = ir.slugify_school(raw_name)
        meta = {"canonical_school_id": cid, "canonical_name": raw_name[:255], "ror_id": None, "country_code": None}
        return cid, meta
    meta = known_schools.get(cid) or {
        "canonical_school_id": cid,
        "canonical_name": raw_name[:255],
        "ror_id": None,
        "country_code": None,
    }
    return cid, meta


def _dense_competition_ranks(scored: list[tuple[str, str, float]]) -> list[tuple[str, str, float, int, bool]]:
    """Assign standard competition ranks (1, 2, 2, 4) by descending score."""
    ordered = sorted(scored, key=lambda x: (-x[2], x[0]))
    counts: dict[float, int] = defaultdict(int)
    for _, _, score in ordered:
        counts[round(score, 4)] += 1
    out = []
    prev_score = None
    rank = 0
    for idx, (cid, raw_name, score) in enumerate(ordered, start=1):
        rounded = round(score, 4)
        if prev_score != rounded:
            rank = idx
            prev_score = rounded
        out.append((cid, raw_name, rounded, rank, counts[rounded] > 1))
    return out


def collect_csrankings(
    edition_year: int,
    *,
    fetcher=default_fetch,
    extra_aliases: dict[str, str] | None = None,
    only_known_schools: bool = True,
) -> dict:
    """Compute CS rankings from CSRankings' open generated-author-info.csv over a 5-year window."""
    subject_code, subject_label, scope_note = ir.provider_subject_meta("csrankings", "cs")
    known_schools, aliases = load_school_catalog()
    if extra_aliases:
        aliases.update({ir.normalize_name(k): v for k, v in extra_aliases.items()})

    raw_bytes = fetcher(CSRANKINGS_AUTHOR_CSV_URL)
    reader = csv.DictReader(io.StringIO(raw_bytes.decode("utf-8", errors="replace")))
    start_year = edition_year - 4
    # area_totals[canonical_school_id][area] = sum(adjustedcount)
    area_totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    raw_names: dict[str, str] = {}
    used_schools: dict[str, dict] = {}
    alias_rows: list[tuple[str, str, str]] = []
    all_areas: set[str] = set()

    for row in reader:
        try:
            year = int((row.get("year") or "0").strip())
            adj = float((row.get("adjustedcount") or "0").strip())
        except ValueError:
            continue
        if year < start_year or year > edition_year or adj <= 0:
            continue
        dept = (row.get("dept") or "").strip()
        area = (row.get("area") or "").strip().lower()
        if not dept or not area:
            continue
        resolved = _resolve_school(dept, known_schools, aliases, only_known=only_known_schools)
        if resolved is None:
            continue
        cid, meta = resolved
        area_totals[cid][area] += adj
        all_areas.add(area)
        raw_names.setdefault(cid, dept)
        used_schools[cid] = meta
        alias_rows.append(("csrankings", ir.normalize_name(dept), cid))
        alias_rows.append(("cs", cid, cid))

    ir.check(bool(area_totals) and bool(all_areas), "CSRankings CSV yielded no matching schools")
    n_areas = len(all_areas)
    scored: list[tuple[str, str, float]] = []
    for cid, areas in area_totals.items():
        # Standard CSRankings geometric mean of (count + 1) across areas.
        log_sum = sum(math.log(areas.get(a, 0.0) + 1.0) for a in all_areas)
        geom = math.exp(log_sum / n_areas)
        scored.append((cid, raw_names[cid], geom))

    rows = []
    for cid, raw_name, score, rank, tied in _dense_competition_ranks(scored):
        rows.append({
            "canonical_school_id": cid,
            "rank_min": rank,
            "rank_max": rank,
            "rank_display": f"={rank}" if tied else str(rank),
            "is_tied": tied,
            "score": score,
            "raw_school_name": raw_name[:255],
            "source_url": "https://csrankings.org/",
            "origin": "import",
        })
    return ir.build_release_bundle(
        provider="csrankings",
        discipline_id="cs",
        edition_year=edition_year,
        subject_code=subject_code,
        subject_label=subject_label,
        scope_note=scope_note,
        schools=list(used_schools.values()),
        aliases=alias_rows,
        rows=rows,
        origin="import",
        source_url="https://csrankings.org/",
    )


def collect_openalex(
    discipline_id: str,
    edition_year: int,
    *,
    fetcher=default_fetch,
    extra_aliases: dict[str, str] | None = None,
    only_known_schools: bool = True,
) -> dict:
    """Compute bibliometric institutional ranking from OpenAlex grouped works over 5 years."""
    subject_code, subject_label, scope_note = ir.provider_subject_meta("openalex", discipline_id)
    known_schools, aliases = load_school_catalog()
    if extra_aliases:
        aliases.update({ir.normalize_name(k): v for k, v in extra_aliases.items()})

    start_year = edition_year - 4
    filt = f"{OPENALEX_FILTERS[discipline_id]},publication_year:{start_year}-{edition_year},authorships.institutions.country_code:US"
    params = {"filter": filt, "group_by": "authorships.institutions.id", "per-page": "200"}
    api_key = os.getenv("OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key
    url = f"{OPENALEX_WORKS_API_URL}?{urllib.parse.urlencode(params)}"
    payload = json.loads(fetcher(url).decode("utf-8"))
    groups = payload.get("group_by") or []
    ir.check(isinstance(groups, list) and len(groups) > 0, "OpenAlex returned no grouped institutions")

    scored: list[tuple[str, str, float]] = []
    used_schools: dict[str, dict] = {}
    alias_rows: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for item in groups:
        name = (item.get("key_display_name") or "").strip()
        count = item.get("count") or 0
        if not name or count <= 0:
            continue
        resolved = _resolve_school(name, known_schools, aliases, only_known=only_known_schools)
        if resolved is None:
            continue
        cid, meta = resolved
        if cid in seen:
            continue
        seen.add(cid)
        used_schools[cid] = meta
        scored.append((cid, name, float(count)))
        alias_rows.append(("openalex", ir.normalize_name(name), cid))
        alias_rows.append((discipline_id, cid, cid))

    ir.check(bool(scored), f"OpenAlex yielded no matching schools for {discipline_id}")
    rows = []
    for cid, raw_name, score, rank, tied in _dense_competition_ranks(scored):
        rows.append({
            "canonical_school_id": cid,
            "rank_min": rank,
            "rank_max": rank,
            "rank_display": f"={rank}" if tied else str(rank),
            "is_tied": tied,
            "score": score,
            "raw_school_name": raw_name[:255],
            "source_url": "https://openalex.org/",
            "origin": "import",
        })
    return ir.build_release_bundle(
        provider="openalex",
        discipline_id=discipline_id,
        edition_year=edition_year,
        subject_code=subject_code,
        subject_label=subject_label,
        scope_note=scope_note,
        schools=list(used_schools.values()),
        aliases=alias_rows,
        rows=rows,
        origin="import",
        source_url="https://openalex.org/",
    )


def _gras_rows(fetcher, path: str) -> list[dict]:
    # The rendered table shows only the first page. Nuxt preloads the full list.
    html = fetcher(GRAS_ORIGIN + path).decode("utf-8")
    asset = re.search(r'href="(/_nuxt/static/\d+' + re.escape(path) + r'/payload\.js)"', html)
    ir.check(asset is not None, f"GRAS payload link missing for {path}")
    payload = fetcher(GRAS_ORIGIN + asset[1]).decode("utf-8").strip()

    # Read the JSON argument table and field references without executing remote JS.
    prefix = f'__NUXT_JSONP__("{path}", (function('
    ir.check(payload.startswith(prefix) and payload.endswith(")));"), f"unexpected GRAS payload for {path}")
    params, _, body = payload[len(prefix):-4].partition("){")
    body, _, args = body.rpartition("}(")
    values = dict(zip(params.split(","), json.loads("[" + args + "]"), strict=True))
    _, _, tail = body.partition("univList:[")
    records, end, _ = tail.partition("]")
    ir.check(records and end, f"GRAS university list missing for {path}")
    rows = []
    for record in records.split("},{"):
        fields = dict(re.findall(r"(?:^|[,{])(ranking|univNameEn|score):([\w$]+)(?=[,}])", record))
        ir.check(all(fields.get(key) in values for key in ("ranking", "univNameEn")),
                 f"unexpected GRAS university record for {path}")
        rows.append({key: values.get(ref) for key, ref in fields.items()})
    return rows


def collect_gras(
    discipline_id: str,
    edition_year: int,
    *,
    fetcher=default_fetch,
    extra_aliases: dict[str, str] | None = None,
    only_known_schools: bool = True,
) -> dict:
    """Fetch ShanghaiRanking GRAS subject rankings JSON and normalize exact & band ranks."""
    subject_code, subject_label, scope_note = ir.provider_subject_meta("gras", discipline_id)
    known_schools, aliases = load_school_catalog()
    if extra_aliases:
        aliases.update({ir.normalize_name(k): v for k, v in extra_aliases.items()})

    path = f"/rankings/gras/{edition_year}/{subject_code}"
    rankings = _gras_rows(fetcher, path)

    used_schools: dict[str, dict] = {}
    alias_rows: list[tuple[str, str, str]] = []
    rows: list[dict] = []
    seen: set[str] = set()
    page_url = GRAS_ORIGIN + path
    for item in rankings:
        name = (item.get("univNameEn") or item.get("name") or "").strip()
        rank_raw = str(item.get("ranking") or item.get("rank") or "").strip()
        if not name or not rank_raw:
            continue
        resolved = _resolve_school(name, known_schools, aliases, only_known=only_known_schools)
        if resolved is None:
            continue
        cid, meta = resolved
        if cid in seen:
            continue
        seen.add(cid)
        rank_min, rank_max, rank_display, is_tied = ir.parse_rank_display(rank_raw)
        score = None
        if item.get("score") not in (None, ""):
            try:
                score = round(float(item["score"]), 4)
            except (TypeError, ValueError):
                score = None
        used_schools[cid] = meta
        alias_rows.append(("gras", ir.normalize_name(name), cid))
        alias_rows.append((discipline_id, cid, cid))
        rows.append({
            "canonical_school_id": cid,
            "rank_min": rank_min,
            "rank_max": rank_max,
            "rank_display": rank_display,
            "is_tied": is_tied,
            "score": score,
            "raw_school_name": name[:255],
            "source_url": page_url,
            "origin": "import",
        })

    ir.check(bool(rows), f"GRAS yielded no matching schools for {discipline_id}")
    rows.sort(key=lambda r: (r["rank_min"], r["rank_max"], r["canonical_school_id"]))
    return ir.build_release_bundle(
        provider="gras",
        discipline_id=discipline_id,
        edition_year=edition_year,
        subject_code=subject_code,
        subject_label=subject_label,
        scope_note=scope_note,
        schools=list(used_schools.values()),
        aliases=alias_rows,
        rows=rows,
        origin="import",
        source_url=page_url,
    )


def collect_ranking(
    provider: str,
    discipline_id: str,
    edition_year: int,
    *,
    mode: str = "collect",
    csv_text: str | None = None,
    fetcher=default_fetch,
    extra_aliases: dict[str, str] | None = None,
    only_known_schools: bool = True,
) -> dict:
    """Dispatch allowlisted ranking collection or validated CSV import."""
    ir.provider_subject_meta(provider, discipline_id)
    if mode == "csv_import" or csv_text is not None:
        ir.check(bool(csv_text and csv_text.strip()), f"{provider} requires non-empty CSV payload")
        _, aliases = load_school_catalog()
        if extra_aliases:
            aliases.update({ir.normalize_name(k): v for k, v in extra_aliases.items()})
        return ir.parse_ranking_csv(
            csv_text,
            provider=provider,
            discipline_id=discipline_id,
            edition_year=edition_year,
            aliases=aliases,
            default_origin="manual" if mode == "csv_import" else "import",
        )
    if provider == "csrankings":
        return collect_csrankings(edition_year, fetcher=fetcher, extra_aliases=extra_aliases, only_known_schools=only_known_schools)
    if provider == "openalex":
        return collect_openalex(discipline_id, edition_year, fetcher=fetcher, extra_aliases=extra_aliases, only_known_schools=only_known_schools)
    if provider == "gras":
        return collect_gras(discipline_id, edition_year, fetcher=fetcher, extra_aliases=extra_aliases, only_known_schools=only_known_schools)
    raise ValueError(f"provider {provider!r} requires csv_import mode (no fragile scraping)")
