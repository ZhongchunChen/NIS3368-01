"""Validate, diff, stage, and publish independent multi-provider subject rankings."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urlparse

from database.init_mysql import json_text, sql_value

DISCIPLINES = ("cs", "math", "microelectronics", "bio")

# Authoritative provider-discipline matrix and display scope metadata.
PROVIDERS = {
    "usnews_grad": {
        "name": "U.S. News 研究生院排名",
        "short_name": "USN",
        "mode": "csv_import",
        "disciplines": {
            "cs": ("usnews_cs", "CS", "U.S. News Best Graduate Schools 计算机科学排名"),
            "math": ("usnews_math", "Math", "U.S. News Best Graduate Schools 数学排名"),
            "microelectronics": ("usnews_ee", "EE", "U.S. News 研究生院宽口径 EE 排名，非独立微电子榜"),
            "bio": ("usnews_bio", "Bio", "U.S. News Best Graduate Schools 生物学排名"),
        },
    },
    "csrankings": {
        "name": "CSRankings 开源顶会榜",
        "short_name": "CSRankings",
        "mode": "collect",
        "disciplines": {
            "cs": ("csrankings_cs", "CS", "基于 CSRankings 开源仓库顶会统计计算，仅覆盖计算机科学"),
        },
    },
    "openalex": {
        "name": "OpenAlex 开源科研产出榜",
        "short_name": "OpenAlex",
        "mode": "collect",
        "disciplines": {
            "cs": ("openalex_cs", "CS", "基于 OpenAlex 近五年计算机文献计量产出计算，非商业主观榜"),
            "math": ("openalex_math", "Math", "基于 OpenAlex 近五年数学文献计量产出计算，非商业主观榜"),
            "microelectronics": ("openalex_micro", "Micro", "基于 OpenAlex 近五年微电子与集成电路主题产出计算，非商业主观榜"),
            "bio": ("openalex_bio", "Bio", "基于 OpenAlex 近五年生物学文献计量产出计算，非商业主观榜"),
        },
    },
    "gras": {
        "name": "软科世界一流学科排名 (GRAS)",
        "short_name": "GRAS",
        "mode": "collect",
        "disciplines": {
            "cs": ("AS0210", "CS", "软科 GRAS Computer Science & Engineering，Top 50 后为区间名次"),
            "math": ("AS0101", "Math", "软科 GRAS Mathematics，Top 50 后为区间名次"),
            "microelectronics": ("AS0202", "EE", "软科 GRAS 宽口径 Electrical & Electronic Engineering，非独立微电子榜"),
            "bio": ("AS0301", "Bio", "软科 GRAS Biological Sciences，Top 50 后为区间名次"),
        },
    },
    "qs_subject": {
        "name": "QS 世界大学学科排名",
        "short_name": "QS",
        "mode": "csv_import",
        "disciplines": {
            "cs": ("qs_cs", "CS", "QS Computer Science and Information Systems，50/100 名后为区间名次"),
            "math": ("qs_math", "Math", "QS Mathematics，50/100 名后为区间名次"),
            "microelectronics": ("qs_ee", "EE", "QS 宽口径 Engineering - Electrical and Electronic，非独立微电子榜"),
            "bio": ("qs_bio", "Bio", "QS Biological Sciences，50/100 名后为区间名次"),
        },
    },
}

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RANGE_RE = re.compile(r"^(?:=|T-|#)?(\d{1,4})\s*[-–—]\s*(\d{1,4})$")
SINGLE_RE = re.compile(r"^(=|T-|#)?(\d{1,4})(\+)?$")


def check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def normalize_name(name: str) -> str:
    text = (name or "").strip().lower()
    text = re.sub(r"[,\u2013\u2014\-/()]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def slugify_school(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    slug = slug[:64].strip("-")
    check(bool(slug) and bool(SLUG_RE.fullmatch(slug)), f"invalid school identifier: {value!r}")
    return slug


def sanitize_https_url(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    check(parsed.scheme == "https" and bool(parsed.netloc) and not parsed.username and not parsed.password,
          f"invalid https source_url: {raw!r}")
    return raw


def parse_rank_display(raw: str) -> tuple[int, int, str, bool]:
    text = (raw or "").strip()
    check(bool(text) and len(text) <= 32, f"invalid rank display: {raw!r}")
    m = RANGE_RE.fullmatch(text)
    if m:
        low, high = int(m.group(1)), int(m.group(2))
        check(1 <= low <= high <= 5000, f"rank range out of bounds: {raw!r}")
        return low, high, f"{low}-{high}", False
    m = SINGLE_RE.fullmatch(text)
    if m:
        prefix, num_s, plus = m.group(1) or "", m.group(2), m.group(3) or ""
        num = int(num_s)
        check(1 <= num <= 5000, f"rank out of bounds: {raw!r}")
        tied = prefix in ("=", "T-")
        display = f"={num}" if tied else f"{num}{plus}"
        return num, num, display, tied
    raise ValueError(f"unsupported rank format: {raw!r}")


def provider_subject_meta(provider: str, discipline_id: str) -> tuple[str, str, str]:
    check(provider in PROVIDERS, f"unsupported ranking provider: {provider!r}")
    check(discipline_id in DISCIPLINES, f"unsupported discipline: {discipline_id!r}")
    mapping = PROVIDERS[provider]["disciplines"]
    check(discipline_id in mapping, f"provider {provider!r} does not cover discipline {discipline_id!r}")
    return mapping[discipline_id]


def parse_ranking_csv(
    csv_text: str,
    *,
    provider: str,
    discipline_id: str,
    edition_year: int,
    aliases: dict[str, str] | None = None,
    default_origin: str = "import",
    default_source_url: str | None = None,
    max_rows: int = 2000,
) -> dict:
    """Parse and validate a CSV payload into a normalized ranking release bundle."""
    subject_code, subject_label, scope_note = provider_subject_meta(provider, discipline_id)
    check(2000 <= int(edition_year) <= 2100, f"invalid edition_year: {edition_year}")
    check(default_origin in ("import", "manual"), f"invalid origin: {default_origin}")
    check(isinstance(csv_text, str) and 0 < len(csv_text.encode("utf-8")) <= 2 * 1024 * 1024, "empty or oversized CSV")

    alias_map = {normalize_name(k): v for k, v in (aliases or {}).items()}
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    check(reader.fieldnames is not None, "missing CSV header")
    headers = {h.strip().lower() for h in reader.fieldnames if h}
    check("school" in headers or "canonical_school_id" in headers, "CSV must include 'school' or 'canonical_school_id'")
    check("rank" in headers or "rank_display" in headers, "CSV must include 'rank' or 'rank_display'")

    schools: dict[str, dict] = {}
    alias_rows: list[tuple[str, str, str]] = []
    ranking_rows: list[dict] = []
    seen_schools: set[str] = set()

    for idx, raw_row in enumerate(reader, start=2):
        check(len(ranking_rows) < max_rows, f"CSV exceeds max rows ({max_rows})")
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw_row.items()}
        raw_school = row.get("school") or row.get("raw_school_name") or row.get("canonical_school_id") or ""
        check(bool(raw_school), f"row {idx}: missing school")
        explicit_id = row.get("canonical_school_id") or ""
        if explicit_id:
            canonical_id = slugify_school(explicit_id)
        else:
            norm = normalize_name(raw_school)
            canonical_id = alias_map.get(norm) or slugify_school(raw_school)
        check(canonical_id not in seen_schools, f"row {idx}: duplicate canonical school {canonical_id!r}")
        seen_schools.add(canonical_id)

        rank_text = row.get("rank_display") or row.get("rank") or ""
        rank_min, rank_max, rank_display, is_tied = parse_rank_display(rank_text)

        score_val = None
        if row.get("score"):
            score_val = round(float(row["score"]), 4)
            check(score_val >= 0, f"row {idx}: negative score")

        origin = row.get("origin") or default_origin
        check(origin in ("import", "manual"), f"row {idx}: invalid origin {origin!r}")
        src_url = sanitize_https_url(row.get("source_url") or default_source_url)
        ror_id = sanitize_https_url(row.get("ror_id")) if row.get("ror_id") else None
        country = (row.get("country_code") or "").upper() or None
        if country is not None:
            check(bool(re.fullmatch(r"[A-Z]{2}", country)), f"row {idx}: invalid country_code {country!r}")

        schools[canonical_id] = {
            "canonical_school_id": canonical_id,
            "canonical_name": raw_school[:255],
            "ror_id": ror_id,
            "country_code": country,
        }
        alias_rows.append((provider, normalize_name(raw_school), canonical_id))
        if row.get("school_key"):
            alias_rows.append((discipline_id, row["school_key"], canonical_id))

        ranking_rows.append({
            "canonical_school_id": canonical_id,
            "rank_min": rank_min,
            "rank_max": rank_max,
            "rank_display": rank_display,
            "is_tied": is_tied,
            "score": score_val,
            "raw_school_name": raw_school[:255],
            "source_url": src_url,
            "origin": origin,
        })

    check(len(ranking_rows) > 0, "CSV contains no ranking rows")
    ranking_rows.sort(key=lambda r: (r["rank_min"], r["rank_max"], r["canonical_school_id"]))
    return build_release_bundle(
        provider=provider,
        discipline_id=discipline_id,
        edition_year=int(edition_year),
        subject_code=subject_code,
        subject_label=subject_label,
        scope_note=scope_note,
        schools=list(schools.values()),
        aliases=alias_rows,
        rows=ranking_rows,
        origin=default_origin,
        source_url=sanitize_https_url(default_source_url),
    )


def build_release_bundle(
    *,
    provider: str,
    discipline_id: str,
    edition_year: int,
    subject_code: str,
    subject_label: str,
    scope_note: str,
    schools: list[dict],
    aliases: list[tuple[str, str, str]],
    rows: list[dict],
    origin: str = "import",
    source_url: str | None = None,
    observed_at: str | None = None,
) -> dict:
    check(len(rows) > 0, "ranking release must contain at least one row")
    canonical_payload = {
        "provider": provider,
        "discipline_id": discipline_id,
        "edition_year": edition_year,
        "subject_code": subject_code,
        "rows": [
            {
                "canonical_school_id": r["canonical_school_id"],
                "rank_min": r["rank_min"],
                "rank_max": r["rank_max"],
                "rank_display": r["rank_display"],
                "score": r.get("score"),
                "origin": r.get("origin", origin),
            }
            for r in sorted(rows, key=lambda x: x["canonical_school_id"])
        ],
    }
    release_id = hashlib.sha256(
        json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    obs = observed_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    dedup_aliases = sorted(set(aliases))
    return {
        "release_id": release_id,
        "provider": provider,
        "discipline_id": discipline_id,
        "edition_year": edition_year,
        "subject_code": subject_code,
        "subject_label": subject_label,
        "scope_note": scope_note,
        "origin": origin,
        "source_url": source_url,
        "observed_at": obs,
        "schools": schools,
        "aliases": dedup_aliases,
        "rows": rows,
    }


def compute_diff(previous_rows: dict[str, str], next_rows: list[dict]) -> dict:
    """Compare candidate rows against the currently published map {canonical_school_id: rank_display}."""
    next_map = {r["canonical_school_id"]: r["rank_display"] for r in next_rows}
    added = sorted(set(next_map) - set(previous_rows))
    removed = sorted(set(previous_rows) - set(next_map))
    changed = []
    unchanged = 0
    for sid in sorted(set(next_map) & set(previous_rows)):
        if previous_rows[sid] != next_map[sid]:
            changed.append({"school": sid, "before": previous_rows[sid], "after": next_map[sid]})
        else:
            unchanged += 1
    return {
        "total": len(next_rows),
        "added": len(added),
        "changed": len(changed),
        "removed": len(removed),
        "unchanged": unchanged,
        "sampleChanges": changed[:10],
    }


def write_stage_sql(stream, bundle: dict, diff_summary: dict, *, job_id: int | None = None, publish: bool = False, actor: str = "cli") -> None:
    """Emit an atomic SQL transaction to stage (and optionally publish) a ranking release."""
    w = stream.write
    w("SET NAMES utf8mb4;\nSTART TRANSACTION;\n")
    for s in bundle["schools"]:
        w(
            "INSERT INTO canonical_schools (canonical_school_id, canonical_name, ror_id, country_code) VALUES ("
            f"{sql_value(s['canonical_school_id'])}, {sql_value(s['canonical_name'])}, "
            f"{sql_value(s.get('ror_id'))}, {sql_value(s.get('country_code'))}) "
            "ON DUPLICATE KEY UPDATE canonical_name = VALUES(canonical_name), "
            "ror_id = COALESCE(canonical_schools.ror_id, VALUES(ror_id)), "
            "country_code = COALESCE(canonical_schools.country_code, VALUES(country_code));\n"
        )
    for src, raw_key, cid in bundle["aliases"]:
        w(
            "INSERT INTO school_aliases (source_system, raw_key, canonical_school_id) VALUES ("
            f"{sql_value(src)}, {sql_value(raw_key)}, {sql_value(cid)}) "
            "ON DUPLICATE KEY UPDATE canonical_school_id = VALUES(canonical_school_id);\n"
        )
    status = "published" if publish else "staged"
    if publish:
        w(
            "UPDATE ranking_releases SET status = 'superseded' "
            f"WHERE provider = {sql_value(bundle['provider'])} "
            f"AND discipline_id = {sql_value(bundle['discipline_id'])} "
            f"AND status = 'published' AND release_id <> {sql_value(bundle['release_id'])};\n"
        )
    pub_at = "NOW()" if publish else "NULL"
    pub_by = sql_value(actor) if publish else "NULL"
    w(
        "INSERT INTO ranking_releases "
        "(release_id, provider, discipline_id, edition_year, subject_code, subject_label, scope_note, "
        "status, origin, source_url, row_count, diff_summary, observed_at, published_at, published_by) VALUES ("
        f"{sql_value(bundle['release_id'])}, {sql_value(bundle['provider'])}, {sql_value(bundle['discipline_id'])}, "
        f"{int(bundle['edition_year'])}, {sql_value(bundle['subject_code'])}, {sql_value(bundle['subject_label'])}, "
        f"{sql_value(bundle['scope_note'])}, {sql_value(status)}, {sql_value(bundle['origin'])}, "
        f"{sql_value(bundle.get('source_url'))}, {len(bundle['rows'])}, {sql_value(json_text(diff_summary))}, "
        f"{sql_value(bundle['observed_at'])}, {pub_at}, {pub_by}) "
        "ON DUPLICATE KEY UPDATE "
        "diff_summary = VALUES(diff_summary), observed_at = VALUES(observed_at), "
        f"status = {sql_value(status)}, published_at = COALESCE(published_at, {pub_at}), published_by = COALESCE(published_by, {pub_by});\n"
    )
    w(f"DELETE FROM school_subject_rankings WHERE release_id = {sql_value(bundle['release_id'])};\n")
    for r in bundle["rows"]:
        score_sql = "NULL" if r.get("score") is None else f"{float(r['score']):.4f}"
        w(
            "INSERT INTO school_subject_rankings "
            "(release_id, canonical_school_id, provider, discipline_id, edition_year, "
            "rank_min, rank_max, rank_display, is_tied, score, raw_school_name, source_url, origin) VALUES ("
            f"{sql_value(bundle['release_id'])}, {sql_value(r['canonical_school_id'])}, "
            f"{sql_value(bundle['provider'])}, {sql_value(bundle['discipline_id'])}, {int(bundle['edition_year'])}, "
            f"{int(r['rank_min'])}, {int(r['rank_max'])}, {sql_value(r['rank_display'])}, "
            f"{1 if r.get('is_tied') else 0}, {score_sql}, {sql_value(r['raw_school_name'])}, "
            f"{sql_value(r.get('source_url'))}, {sql_value(r.get('origin', bundle['origin']))});\n"
        )
    if job_id is not None:
        job_status = "published" if publish else "staged"
        w(
            f"UPDATE ranking_update_jobs SET status = {sql_value(job_status)}, "
            f"release_id = {sql_value(bundle['release_id'])}, diff_summary = {sql_value(json_text(diff_summary))}, "
            "error_message = NULL, finished_at = NOW() "
            f"WHERE id = {int(job_id)};\n"
        )
    w("COMMIT;\n")


def write_publish_sql(stream, release_id: str, actor: str = "cli") -> None:
    check(bool(re.fullmatch(r"[0-9a-f]{64}", release_id)), "invalid release_id")
    w = stream.write
    w("SET NAMES utf8mb4;\nSTART TRANSACTION;\n")
    w(
        "SELECT provider, discipline_id INTO @p, @d FROM ranking_releases "
        f"WHERE release_id = {sql_value(release_id)} AND status = 'staged' FOR UPDATE;\n"
    )
    w(
        "UPDATE ranking_releases SET status = 'superseded' "
        f"WHERE provider = @p AND discipline_id = @d AND status = 'published' AND release_id <> {sql_value(release_id)};\n"
    )
    w(
        "UPDATE ranking_releases SET status = 'published', published_at = NOW(), "
        f"published_by = {sql_value(actor)} WHERE release_id = {sql_value(release_id)} AND status = 'staged';\n"
    )
    w(
        "UPDATE ranking_update_jobs SET status = 'published', approved_by = "
        f"{sql_value(actor)}, approved_at = NOW() WHERE release_id = {sql_value(release_id)} AND status = 'staged';\n"
    )
    w("COMMIT;\n")


def run_mysql(command: list[str], sql_writer, *, env=None) -> str:
    with TemporaryFile("w+", encoding="utf-8") as handle:
        sql_writer(handle)
        handle.seek(0)
        proc = subprocess.run(command, stdin=handle, capture_output=True, text=True, check=False, env=env)
        if proc.returncode != 0:
            raise RuntimeError(f"mysql failed ({proc.returncode}): {proc.stderr.strip()}")
        return proc.stdout


def query_published_rows(command: list[str], provider: str, discipline_id: str, *, env=None) -> dict[str, str]:
    sql = (
        "SELECT r.canonical_school_id, r.rank_display "
        "FROM school_subject_rankings r "
        "JOIN ranking_releases rel ON rel.release_id = r.release_id "
        f"WHERE rel.provider = {sql_value(provider)} AND rel.discipline_id = {sql_value(discipline_id)} "
        "AND rel.status = 'published' "
        "ORDER BY rel.edition_year DESC, rel.published_at DESC;\n"
    )
    out = run_mysql([*command, "--batch", "--skip-column-names"], lambda s: s.write(sql), env=env)
    result: dict[str, str] = {}
    for line in out.splitlines():
        if "\t" not in line:
            continue
        cid, disp = line.split("\t", 1)
        result.setdefault(cid, disp)
    return result


def query_aliases(command: list[str], provider: str, discipline_id: str, *, env=None) -> dict[str, str]:
    sql = (
        "SELECT raw_key, canonical_school_id FROM school_aliases "
        f"WHERE source_system IN ({sql_value(provider)}, {sql_value(discipline_id)});\n"
    )
    out = run_mysql([*command, "--batch", "--skip-column-names"], lambda s: s.write(sql), env=env)
    aliases: dict[str, str] = {}
    for line in out.splitlines():
        if "\t" in line:
            raw_key, cid = line.split("\t", 1)
            aliases[normalize_name(raw_key)] = cid
    return aliases


def stage_to_mysql(command: list[str], bundle: dict, *, job_id: int | None = None, publish: bool = False, actor: str = "cli", env=None) -> dict:
    previous = query_published_rows(command, bundle["provider"], bundle["discipline_id"], env=env)
    diff = compute_diff(previous, bundle["rows"])
    run_mysql(command, lambda s: write_stage_sql(s, bundle, diff, job_id=job_id, publish=publish, actor=actor), env=env)
    return diff


def publish_in_mysql(command: list[str], release_id: str, *, actor: str = "cli", env=None) -> None:
    run_mysql(command, lambda s: write_publish_sql(s, release_id, actor=actor), env=env)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True, choices=sorted(PROVIDERS))
    parser.add_argument("--discipline", required=True, choices=DISCIPLINES)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--origin", default="import", choices=("import", "manual"))
    parser.add_argument("--source-url", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    bundle = parse_ranking_csv(
        args.csv.read_text(encoding="utf-8"),
        provider=args.provider,
        discipline_id=args.discipline,
        edition_year=args.year,
        default_origin=args.origin,
        default_source_url=args.source_url,
    )
    if args.dry_run:
        print(json.dumps({"releaseId": bundle["release_id"], "rows": len(bundle["rows"]), "subjectLabel": bundle["subject_label"]}, ensure_ascii=False))
        return
    buf = io.StringIO()
    write_stage_sql(buf, bundle, compute_diff({}, bundle["rows"]))
    print(buf.getvalue())


if __name__ == "__main__":
    main()
