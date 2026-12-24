#!/usr/bin/env python3
"""Create the MySQL schema and import the checked local faculty snapshot."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryFile
from zipfile import BadZipFile, ZipFile


SCRIPT_DIR = Path(__file__).resolve().parent
MAX_BATCH_BYTES = 400_000

# Dependency order for inserts. Identifiers here are part of the schema.
TABLE_COLUMNS = {
    "schools": (
        "snapshot_date", "school_key", "name_en", "name_zh", "short_name",
        "us_news_rank", "source_rank_row", "rank_source_url", "archive_name",
        "coverage", "programs", "sources", "csrankings_coverage",
    ),
    "faculty": (
        "snapshot_date", "faculty_id", "school_key", "name", "title", "role_group",
        "scope_basis", "appointment_as_of", "appointment_source_url",
        "official_profile_url", "personal_homepage_url", "portrait_url", "dblp_pid",
        "dblp_indexed_total", "scholar_url", "scholar_total_citations",
        "scholar_observed_at", "profile",
    ),
    "faculty_research_evidence": (
        "snapshot_date", "faculty_id", "evidence_kind", "source_position",
        "evidence_text", "source_url", "evidence",
    ),
    "faculty_admission_notices": (
        "snapshot_date", "faculty_id", "source_position", "notice_year", "year_basis",
        "degree", "status", "planned_min", "planned_max", "source_url", "notice",
    ),
    "faculty_venue_counts": (
        "snapshot_date", "faculty_id", "venue_code", "source_count", "source_url",
    ),
    "publications": (
        "snapshot_date", "dblp_key", "publication_year", "title", "venue", "url",
    ),
    "faculty_publications": ("snapshot_date", "faculty_id", "dblp_key", "source_metadata"),
}
UPSERT_KEYS = {
    "schools": ("snapshot_date", "school_key"),
    "faculty": ("snapshot_date", "faculty_id"),
    "faculty_venue_counts": ("snapshot_date", "faculty_id", "venue_code"),
    "publications": ("snapshot_date", "dblp_key"),
    "faculty_publications": ("snapshot_date", "faculty_id", "dblp_key"),
}
# Positions are presentation order, not identities. A published list can be reordered.
POSITIONED_ROWS = {
    "faculty_research_evidence": ("evidence_kind", "evidence"),
    "faculty_admission_notices": (None, "notice"),
}


def json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def read_jsonl(archive, member):
    with archive.open(member) as source:
        for line_number, line in enumerate(source, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except ValueError as error:
                    raise ValueError(f"{member} 第 {line_number} 行 JSON 无效") from error


def require_equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}不一致，实际 {actual!r}，预期 {expected!r}")


def add_faculty(rows, snapshot_date, record, paper_window):
    faculty_key = (snapshot_date, record["id"])
    appointment = record["current_appointment"]
    dblp = record.get("dblp") or {}
    scholar = record.get("google_scholar") or {}
    rankings = record.get("csrankings") or {}
    rows["faculty"].append((
        *faculty_key, record["school_key"], record["name"], record["title"]["value"],
        record["role_group"], record["scope_basis"], appointment["as_of"],
        appointment["source"], record.get("official_profile") or None,
        record.get("personal_homepage") or None, (record.get("portrait") or {}).get("url"),
        dblp.get("pid"), dblp.get("indexed_total"), scholar.get("url") or None,
        scholar.get("total_citations"), scholar.get("observed_at"), json_text(record),
    ))

    curated = record.get("curated_research")
    evidence_groups = (
        ("official_topic", record.get("official_topics", []), "value", None),
        ("research_statement", record.get("research_statements", []), "quote", None),
        ("curated_research", [curated] if curated else [], "summary", None),
        ("paper_topic", record.get("recent_topic_evidence", []), "label", None),
        ("csrankings_area", rankings.get("conference_topics", []), "label",
         rankings.get("venue_source")),
    )
    for kind, items, text_field, default_source in evidence_groups:
        for position, evidence in enumerate(items, 1):
            links = evidence.get("sources") or []
            source = evidence.get("source") or next(iter(links), default_source)
            rows["faculty_research_evidence"].append((
                *faculty_key, kind, position, evidence[text_field], source, json_text(evidence),
            ))

    for position, notice in enumerate(record["admissions"]["verified_notices"], 1):
        rows["faculty_admission_notices"].append((
            *faculty_key, position, notice["year"], notice.get("year_basis"),
            notice["degree"], notice["status"], notice.get("planned_min"),
            notice.get("planned_max"), notice["source"], json_text(notice),
        ))

    for venue, count in rankings.get(f"venue_counts_{paper_window}", {}).items():
        rows["faculty_venue_counts"].append((
            *faculty_key, venue, Decimal(str(count)), rankings["venue_source"],
        ))


def load_archive(data_dir, school, snapshot_date, paper_years, rows, faculty_ids, works):
    school_key = school["school_key"]
    year_from, year_to = paper_years
    paper_window = f"{year_from}_{year_to}"
    archive_name = school["package"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+\.zip", archive_name):
        raise ValueError(f"学校压缩包文件名无效：{archive_name!r}")
    archive_path = data_dir / "分校压缩包" / archive_name
    with ZipFile(archive_path) as archive:
        coverage = json.loads(archive.read("coverage.json"))
        if coverage != school:
            raise ValueError("coverage.json 与总清单的学校记录不一致")
        programs = json.loads(archive.read("programs.json"))
        if programs != school["programs"]:
            raise ValueError("programs.json 与总清单的申请入口不一致")
        rows["schools"].append((
            snapshot_date, school_key, school["school"], school["name_zh"], school["short"],
            school["rank"], school["row"], school["rank_source"], archive_name,
            json_text(coverage), json_text(programs),
            json_text(json.loads(archive.read("sources.json"))),
            json_text(json.loads(archive.read("csrankings_coverage.json"))),
        ))

        school_faculty_ids = set()
        refreshed_dblp_ids = set()
        for record in read_jsonl(archive, "faculty.jsonl"):
            faculty_id = record["id"]
            if faculty_id in faculty_ids:
                raise ValueError(f"导师 ID 重复：{faculty_id}")
            require_equal(record["school_key"], school_key, f"{faculty_id} 对应学校")
            profile_date = date.fromisoformat(record["as_of"]).isoformat()
            if profile_date > snapshot_date:
                raise ValueError(f"{faculty_id} 的档案日期 {profile_date} 晚于发布快照 {snapshot_date}")
            faculty_ids.add(faculty_id)
            school_faculty_ids.add(faculty_id)
            if (record.get("dblp") or {}).get("as_of") == snapshot_date:
                refreshed_dblp_ids.add(faculty_id)
            add_faculty(rows, snapshot_date, record, paper_window)

        author_works = set()
        school_work_keys = set()
        multi = "unified_author_work_rows" in school
        ledger = ("works_" if multi else "publications_") + paper_window + ".jsonl"
        for paper in read_jsonl(archive, ledger):
            faculty_id = paper["faculty_id"]
            # Preserve the existing relational key. Only actual DBLP entries have a
            # dblp_key in the source. Others use the namespaced work ID.
            dblp_key = paper["work_id" if multi else "dblp_key"]
            if multi and (not paper.get("evidence") or paper.get("kind") not in {"published", "preprint", "other"}):
                raise ValueError(f"缺少多源论文证据 {dblp_key}")
            if faculty_id not in school_faculty_ids:
                raise ValueError(f"论文关联指向不在本校档案中的导师：{faculty_id}")
            if not year_from <= paper["year"] <= year_to:
                raise ValueError(f"论文年份超出{paper_window}窗口：{dblp_key}")
            link = (faculty_id, dblp_key)
            if link in author_works:
                raise ValueError(f"导师与论文关联重复：{link!r}")
            metadata = {key: paper[key] for key in ("year", "title", "venue")}
            metadata["url"] = paper.get("url") or None
            if multi:
                metadata.update(kind=paper["kind"], doi=paper.get("doi"),
                                evidence=paper["evidence"], dblp_key=paper.get("dblp_key"))
                for field in ("versions","merge_reasons","linked_version"):
                    if field in paper:metadata[field]=paper[field]
            refreshed = faculty_id in refreshed_dblp_ids
            # A coauthor may still carry the previous DBLP data after a failed refresh.
            existing = works.get(dblp_key)
            if existing is None or (not multi and refreshed and not existing[0]) or (
                multi and (bool(metadata.get("dblp_key")), metadata["kind"]=="published",metadata["kind"]=="preprint") >
                (bool(existing[1].get("dblp_key")), existing[1]["kind"]=="published",existing[1]["kind"]=="preprint")
            ):
                works[dblp_key] = (refreshed, metadata)
            author_works.add(link)
            school_work_keys.add(dblp_key)
            rows["faculty_publications"].append((snapshot_date, *link, metadata))

        require_equal(len(school_faculty_ids), school["coverage"]["personnel"], "导师数")
        require_equal(len(author_works), school["unified_author_work_rows" if multi else "recent_author_work_rows"], "导师论文关联数")
        require_equal(len(school_work_keys), school["distinct_unified_works" if multi else "distinct_recent_dblp_works"], "去重论文数")


def require_cs_manifest(manifest):
    # Legacy CS exports predate the discipline field.
    if manifest.get("discipline", "cs") != "cs":
        raise ValueError("CS 导入器拒绝非 CS 学科快照")


def load_snapshot(data_dir):
    manifest = json.loads((data_dir / "覆盖与来源.json").read_bytes())
    require_cs_manifest(manifest)
    snapshot_day = date.fromisoformat(manifest["as_of"])
    snapshot_date = snapshot_day.isoformat()
    paper_years = (snapshot_day.year - 4, snapshot_day.year)
    schools = manifest["schools"]
    require_equal(len(schools), manifest["school_count"], "学校数")
    require_equal(len({school["school_key"] for school in schools}), len(schools), "唯一学校键数")
    require_equal(len({school["package"] for school in schools}), len(schools), "唯一学校压缩包数")

    rows = {table: [] for table in TABLE_COLUMNS}
    faculty_ids = set()
    works = {}
    for school in schools:
        try:
            require_equal(school["as_of"], snapshot_date, "学校快照日期")
            load_archive(data_dir, school, snapshot_date, paper_years, rows, faculty_ids, works)
        except (OSError, BadZipFile, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{school['package']}：{error}") from error

    rows["publications"].extend(
        (snapshot_date, key, data["year"], data["title"], data["venue"], data["url"])
        for key, (_, data) in works.items()
    )
    rows["faculty_publications"] = [
        (day, faculty_id, key, None if "evidence" not in data and data == works[key][1] else json_text(data))
        for day, faculty_id, key, data in rows["faculty_publications"]
    ]
    totals = manifest["totals"]
    require_equal(len(rows["faculty"]), totals["personnel"], "全库导师数")
    multi = "unified_author_work_rows" in totals
    require_equal(len(works), totals["distinct_unified_works" if multi else "distinct_recent_dblp_works_across_schools"], "全库去重论文数")
    require_equal(len(rows["faculty_publications"]), totals["unified_author_work_rows" if multi else "recent_author_work_rows"], "全库导师论文关联数")
    return snapshot_date, paper_years, manifest, rows


def sql_value(value):
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("会议计数必须是有限数字")
        return format(value, "f")
    # Keep hex escaping, but let the column determine comparison collation.
    # CONVERT(... USING utf8mb4) has the same coercibility as a column on MySQL 8.
    return f"_utf8mb4 X'{value.encode('utf-8').hex()}'"


def sql_row(values):
    return "(" + ", ".join(map(sql_value, values)) + ")"


def write_inserts(output, table, columns, rows, *, keys=None):
    identifiers = ", ".join(f"`{column}`" for column in columns)
    prefix = f"INSERT INTO `{table}` ({identifiers}) VALUES\n".encode("ascii")
    suffix = b";\n"
    if keys is not None:
        updates = ", ".join(
            f"`{column}` = COALESCE(incoming.`{column}`, `{table}`.`{column}`)"
            for column in columns if column not in keys
        )
        suffix = f" AS incoming\nON DUPLICATE KEY UPDATE {updates};\n".encode("ascii")
    batch = []
    base_bytes = len(prefix) + len(suffix)
    batch_bytes = base_bytes
    for values in rows:
        row = sql_row(values).encode("ascii")
        if batch and batch_bytes + len(row) + 2 > MAX_BATCH_BYTES:
            output.write(prefix + b",\n".join(batch) + suffix)
            batch.clear()
            batch_bytes = base_bytes
        batch.append(row)
        batch_bytes += len(row) + 2
    if batch:
        output.write(prefix + b",\n".join(batch) + suffix)


def write_positioned_rows(output, table, columns, rows):
    if not rows:
        return
    group, content = POSITIONED_ROWS[table]
    grouping = ["snapshot_date", "faculty_id"]
    if group:
        grouping.append(group)
    joined = " AND ".join(f"persisted.`{key}` = incoming.`{key}`" for key in grouping)
    partition = ", ".join(f"incoming.`{key}`" for key in grouping)
    stage = f"stage_{table}"
    identifiers = ", ".join(f"`{column}`" for column in columns)
    next_position = (
        f"ROW_NUMBER() OVER (PARTITION BY {partition} ORDER BY incoming.source_position)"
        f" + COALESCE((SELECT MAX(persisted.source_position) FROM `{table}` persisted WHERE {joined}), 0)"
    )
    selected = ", ".join(
        next_position if column == "source_position" else f"incoming.`{column}`"
        for column in columns
    )
    output.write(f"CREATE TEMPORARY TABLE `{stage}` LIKE `{table}`;\n".encode("ascii"))
    write_inserts(output, stage, columns, rows)
    output.write(f"""
INSERT INTO `{table}` ({identifiers})
SELECT {selected}
FROM (
  SELECT staged.*,
         ROW_NUMBER() OVER (
           PARTITION BY {", ".join(grouping)}, CAST(`{content}` AS CHAR CHARACTER SET utf8mb4) COLLATE utf8mb4_bin
           ORDER BY source_position
         ) AS occurrence
  FROM `{stage}` staged
) AS incoming
WHERE incoming.occurrence = 1 AND NOT EXISTS (
  SELECT 1 FROM `{table}` persisted
  WHERE {joined} AND BINARY CAST(persisted.`{content}` AS CHAR) = BINARY CAST(incoming.`{content}` AS CHAR)
);
DROP TEMPORARY TABLE `{stage}`;
""".encode("ascii"))


def write_snapshot(output, snapshot_date, paper_years, manifest, rows):
    require_cs_manifest(manifest)
    values = sql_row((snapshot_date, *paper_years, json_text(manifest)))
    # The snapshot row serializes concurrent merges for the same date.
    output.write(f"""
SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION';
START TRANSACTION;
INSERT INTO `faculty_snapshots` (`snapshot_date`, `publication_year_from`, `publication_year_to`, `manifest`)
VALUES {values} AS incoming
ON DUPLICATE KEY UPDATE `manifest` = incoming.`manifest`,
  `publication_year_from` = incoming.`publication_year_from`,
  `publication_year_to` = incoming.`publication_year_to`;
""".encode("ascii"))
    for table, columns in TABLE_COLUMNS.items():
        if table in POSITIONED_ROWS:
            write_positioned_rows(output, table, columns, rows[table])
        else:
            write_inserts(output, table, columns, rows[table], keys=UPSERT_KEYS[table])
    output.write(b"COMMIT;\n")


def import_to_mysql(command, database, snapshot=None, *, initialize_schema=True, env=None):
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,63}", database):
        raise ValueError("Invalid MySQL database name")
    with TemporaryFile(mode="w+b") as sql:
        if initialize_schema:
            schema = (SCRIPT_DIR / "schema.sql").read_text(encoding="utf-8")
            sql.write((schema.replace("`jiaoliu`", f"`{database}`") + "\n").encode())
        else:
            sql.write(f"USE `{database}`;\n".encode("ascii"))
        if snapshot:
            write_snapshot(sql, *snapshot)
        sql.seek(0)
        subprocess.run(command, stdin=sql, env=env, check=True)


def mysql_command(args):
    command = [args.mysql_client, "--no-defaults"]
    if args.login_path:
        command.append(f"--login-path={args.login_path}")
    command.extend(("--default-character-set=utf8mb4", "--binary-mode", "--connect-timeout=10"))
    for option in ("host", "port", "user"):
        value = getattr(args, option)
        if value is not None:
            command.append(f"--{option}={value}")
    if args.password:
        command.append("--password")
    return command


def main():
    parser = argparse.ArgumentParser(description="建交留 MySQL 库并导入导师数据。")
    parser.add_argument("--data-dir", type=Path, default=SCRIPT_DIR.parent, help="数据总目录，默认为脚本的上级目录")
    parser.add_argument("--database", default="jiaoliu", help="目标数据库名，默认 jiaoliu")
    parser.add_argument("--mysql-client", default="mysql", help="MySQL 客户端命令或可执行文件路径")
    parser.add_argument("--host", help="MySQL 主机")
    parser.add_argument("--port", type=int, help="MySQL 端口")
    parser.add_argument("--user", help="MySQL 用户名")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument("--login-path", help="mysql_config_editor 配置的登录路径")
    auth.add_argument("--password", action="store_true", help="由 MySQL 客户端交互式提示输入密码")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="离线读取和核对数据，不连接 MySQL")
    mode.add_argument("--schema-only", action="store_true", help="只建库建表，不读取导师数据")
    args = parser.parse_args()

    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,63}", args.database):
        parser.error("数据库名须以字母或下划线开头，最多 64 位，仅含 ASCII 字母、数字和下划线")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("端口须在 1 到 65535 之间")

    try:
        snapshot = None if args.schema_only else load_snapshot(args.data_dir)
        if snapshot:
            snapshot_date, _, _, rows = snapshot
            print(
                f"已校验 {snapshot_date} 数据：{len(rows['schools']):,} 所学校，"
                f"{len(rows['faculty']):,} 条导师档案，{len(rows['publications']):,} 篇去重论文，"
                f"{len(rows['faculty_publications']):,} 条导师论文关联。", flush=True,
            )
        if args.dry_run:
            return 0

        import_to_mysql(mysql_command(args), args.database, snapshot)
        print(f"数据库 {args.database} 已就绪。" if args.schema_only else f"快照已导入 {args.database}。")
    except subprocess.CalledProcessError as error:
        print(f"MySQL 执行失败，退出码 {error.returncode}。请查看上方 MySQL 错误。", file=sys.stderr)
        return 1
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f"初始化失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
