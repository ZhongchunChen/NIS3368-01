"""Read-only MySQL repository for loading faculty profiles, evidence, and attributed papers."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import logging
import os
from typing import Protocol
import unicodedata

from app.config import Settings

logger = logging.getLogger("jiaoliu.ai")
_FALLBACK_DIRECTIONS = "未收录研究方向"


def _valid_manual_edit(field_name: str, value: str) -> bool:
    if not isinstance(value, str) or value.strip() != value:
        return False
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        return False
    if field_name in {"name", "title"}:
        return 0 < len(value) <= 160
    if field_name == "directions":
        return 0 < len(value) <= 400 and value != _FALLBACK_DIRECTIONS
    return False


def apply_revisions_to_documents(
    subject: str,
    docs: list[FacultyDocument],
    revisions: list[dict],
    *,
    preserved_tail_by_id: dict[str, tuple[str, ...]] | None = None,
) -> list[FacultyDocument]:
    """Overlay active/conflict manual revisions onto embedding documents, matching Go ApplyRevisions."""
    if not docs or not revisions:
        return docs
    prefix = f"{subject}__"
    by_fid: dict[str, list[dict]] = {}
    for rev in revisions:
        appt = str(rev.get("appointment_id") or "")
        if not appt.startswith(prefix):
            continue
        fid = appt[len(prefix):]
        if fid:
            by_fid.setdefault(fid, []).append(rev)
    if not by_fid:
        return docs

    updated: list[FacultyDocument] = []
    for doc in docs:
        edits = by_fid.get(doc.faculty_id)
        if not edits:
            updated.append(doc)
            continue
        current = doc
        for rev in edits:
            if int(rev.get("revision") or 0) <= 0 or rev.get("decision") == "release":
                continue
            if rev.get("school_key") != current.school_key:
                continue  # orphan (appointment changed school): stop applying overlay
            field_name = str(rev.get("field_name") or "")
            manual_value = str(rev.get("manual_value") or "")
            if not _valid_manual_edit(field_name, manual_value):
                continue
            if field_name == "name":
                current = replace(current, name=manual_value)
            elif field_name == "title":
                current = replace(current, title=manual_value)
            elif field_name == "directions":
                if subject == "cs":
                    current = replace(current, topics=(manual_value,), statements=())
                else:
                    tail = (preserved_tail_by_id or {}).get(current.faculty_id, ())
                    current = replace(current, topics=(manual_value, *tail))
        updated.append(current)
    return updated


@dataclass(frozen=True)
class PaperRef:
    dblp_key: str
    title: str
    year: int
    venue: str
    kind: str = "legacy"


@dataclass(frozen=True)
class FacultyDocument:
    snapshot_date: str
    faculty_id: str
    school_key: str
    school_name_en: str
    name: str
    title: str
    role_group: str
    topics: tuple[str, ...] = ()
    statements: tuple[str, ...] = ()
    papers: tuple[PaperRef, ...] = ()


class FacultyReadRepository(Protocol):
    def resolve_snapshot_date(self, raw_date: str | None = None) -> str: ...
    def load_snapshot_documents(self, snapshot_date: str) -> list[FacultyDocument]: ...
    def load_faculty_documents(self, snapshot_date: str, faculty_ids: list[str]) -> dict[str, FacultyDocument]: ...


def build_embedding_text(doc: FacultyDocument) -> str:
    """Build deterministic, bounded text used to embed a faculty profile."""
    parts = [
        f"Advisor: {doc.name}",
        f"School: {doc.school_name_en}",
        f"Title: {doc.title}",
    ]
    if doc.topics:
        parts.append("Research topics: " + "; ".join(doc.topics[:20]))
    if doc.statements:
        parts.append("Research summary: " + " ".join(doc.statements[:3])[:1500])
    if doc.papers:
        paper_lines = [f"{p.title} ({p.kind}, {p.venue} {p.year})" for p in doc.papers[:10]]
        parts.append("Recent attributed papers: " + "; ".join(paper_lines))
    return "\n".join(parts)[:4000]


def compute_content_hash(text: str) -> str:
    """Compute SHA-256 fingerprint in memory (no MySQL content_hash column required)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class MySQLFacultyRepository:
    """Read-only PyMySQL loader strictly aligned with database/schema.sql."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _connect(self):
        import pymysql  # type: ignore
        import pymysql.cursors  # type: ignore

        ca = os.getenv("MYSQL_SSL_CA")
        conn = pymysql.connect(
            ssl_ca=ca,
            ssl_verify_cert=bool(ca),
            ssl_verify_identity=bool(ca),
            host=self._settings.mysql_host,
            port=self._settings.mysql_port,
            user=self._settings.mysql_user,
            password=self._settings.mysql_password,
            database=self._settings.mysql_database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=15,
            autocommit=True,
        )
        with conn.cursor() as cur:
            cur.execute("SET SESSION time_zone = '+08:00'")
        return conn

    def resolve_snapshot_date(self, raw_date: str | None = None) -> str:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                if raw_date:
                    cur.execute(
                        "SELECT snapshot_date AS d "
                        "FROM faculty_snapshots WHERE snapshot_date = %s",
                        (raw_date,),
                    )
                else:
                    cur.execute(
                        "SELECT snapshot_date AS d "
                        "FROM faculty_snapshots WHERE COALESCE(manifest->>'$.mock','false') <> 'true' ORDER BY snapshot_date DESC LIMIT 1"
                    )
                row = cur.fetchone()
                if not row or not row["d"]:
                    raise LookupError(f"snapshot not found: {raw_date or 'latest'}")
                return str(row["d"])
        finally:
            conn.close()

    @staticmethod
    def _load_revisions(cur, subject: str) -> list[dict]:
        try:
            cur.execute(
                "SELECT r.appointment_id, r.field_name, r.revision, r.school_key, "
                "r.base_value, r.manual_value, r.decision "
                "FROM advisor_revisions r "
                "JOIN (SELECT appointment_id, field_name, MAX(revision) AS revision "
                "      FROM advisor_revisions WHERE appointment_id LIKE %s "
                "      GROUP BY appointment_id, field_name) latest "
                "USING(appointment_id, field_name, revision) "
                "ORDER BY r.appointment_id, r.field_name",
                (f"{subject}__%",),
            )
            return list(cur.fetchall())
        except Exception as exc:
            # Rolling upgrade from pre-governance schema (MySQL 1146: table doesn't exist).
            if getattr(exc, "args", None) and exc.args[0] == 1146:
                logger.warning("advisor_revisions table missing; skipping governance overlay")
                return []
            raise

    def bio_documents(self):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT snapshot_id, observed_on FROM bio_snapshots "
                        "ORDER BY observed_on DESC, batch_no DESC LIMIT 1")
            batch = cur.fetchone()
            if not batch:
                raise LookupError("no biology snapshot")
            sid = batch["snapshot_id"]
            cur.execute("SELECT faculty_id, school_key, research FROM bio_faculty "
                        "WHERE snapshot_id=%s ORDER BY faculty_id", (sid,))
            people = cur.fetchall()
            cur.execute("SELECT faculty_id, facet_value FROM bio_faculty_facets "
                        "WHERE snapshot_id=%s ORDER BY faculty_id, facet_kind, facet_value", (sid,))
            facets = {}
            for row in cur.fetchall():
                facets.setdefault(row["faculty_id"], []).append(row["facet_value"])
            cur.execute("SELECT faculty_id, title FROM bio_faculty_publications "
                        "WHERE snapshot_id=%s AND title IS NOT NULL AND title <> '' "
                        "ORDER BY faculty_id, (publication_year IS NULL), publication_year DESC, work_id", (sid,))
            titles = {}
            for work in cur.fetchall():
                group = titles.setdefault(work["faculty_id"], [])
                if len(group) < 5:
                    group.append(work["title"])
            revisions = self._load_revisions(cur, "bio")
        tails = {
            row["faculty_id"]: (*facets.get(row["faculty_id"], []), *titles.get(row["faculty_id"], []))
            for row in people
        }
        docs = [
            FacultyDocument(str(batch["observed_on"]), row["faculty_id"], row["school_key"],
                            "", "", "", "bio",
                            topics=(row["research"], *tails[row["faculty_id"]]))
            for row in people
        ]
        return sid, apply_revisions_to_documents("bio", docs, revisions, preserved_tail_by_id=tails)

    def micro_documents(self):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT snapshot_id, observed_on FROM micro_snapshots "
                        "ORDER BY observed_on DESC, batch_no DESC LIMIT 1")
            batch = cur.fetchone()
            if not batch:
                raise LookupError("no microelectronics snapshot")
            sid = batch["snapshot_id"]
            cur.execute("SELECT faculty_id, school_key, research FROM micro_faculty "
                        "WHERE snapshot_id=%s ORDER BY faculty_id", (sid,))
            people = cur.fetchall()
            cur.execute("SELECT faculty_id, title FROM micro_faculty_publications "
                        "WHERE snapshot_id=%s AND kind <> 'other' "
                        "ORDER BY faculty_id, publication_year DESC, work_id", (sid,))
            titles = {}
            for work in cur.fetchall():
                group = titles.setdefault(work["faculty_id"], [])
                if len(group) < 5:
                    group.append(work["title"])
            revisions = self._load_revisions(cur, "microelectronics")
        tails = {row["faculty_id"]: tuple(titles.get(row["faculty_id"], [])) for row in people}
        docs = [
            FacultyDocument(str(batch["observed_on"]), row["faculty_id"], row["school_key"],
                            "", "", "", "microelectronics",
                            topics=(row["research"], *tails[row["faculty_id"]]))
            for row in people
        ]
        return sid, apply_revisions_to_documents("microelectronics", docs, revisions, preserved_tail_by_id=tails)

    def math_documents(self):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT snapshot_id,observed_on FROM math_snapshots "
                        "WHERE method_version='journal-fractional-v1' ORDER BY captured_at DESC,snapshot_id DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                raise LookupError("no math snapshot")
            sid = row["snapshot_id"]
            cur.execute("""SELECT a.program_key,a.person_key,a.roster_role,a.research_interests,p.school_key
                           FROM math_appointments a JOIN math_programs p USING(snapshot_id,program_key)
                           WHERE a.snapshot_id=%s""", (sid,))
            appointments = cur.fetchall()
            cur.execute("""SELECT a.pilot_matches,w.title FROM math_authorships a JOIN math_works w
                           USING(snapshot_id,work_key) WHERE a.snapshot_id=%s AND JSON_LENGTH(a.pilot_matches)>0
                           AND a.openalex_author_id IS NOT NULL ORDER BY w.publication_year DESC,w.work_key""", (sid,))
            papers = {}
            for work in cur.fetchall():
                for owner in json.loads(work["pilot_matches"]).items():
                    papers.setdefault(owner, []).append(work["title"])
            revisions = self._load_revisions(cur, "math")
        docs = []
        tails: dict[str, tuple[str, ...]] = {}
        for a in appointments:
            key = compute_content_hash(json.dumps([a["program_key"], a["person_key"]]))
            labels = [i["label"] for i in json.loads(a["research_interests"])]
            core_papers = tuple(papers.get((a["school_key"], a["person_key"]), [])[:5]) if a["roster_role"] == "core" else ()
            tails[key] = core_papers
            labels.extend(core_papers)
            docs.append(FacultyDocument(str(row["observed_on"]), key, a["school_key"], "", "", "",
                                        a["roster_role"], topics=tuple(labels)))
        return sid, apply_revisions_to_documents("math", docs, revisions, preserved_tail_by_id=tails)

    def load_snapshot_documents(self, snapshot_date: str) -> list[FacultyDocument]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT f.faculty_id, f.school_key, s.name_en AS school_name_en, "
                    "f.name, f.title, f.role_group "
                    "FROM faculty AS f "
                    "JOIN schools AS s ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key "
                    "WHERE f.snapshot_date = %s AND COALESCE(f.profile->>'$.mock','false') <> 'true' "
                    "ORDER BY f.faculty_id ASC",
                    (snapshot_date,),
                )
                faculty_rows = cur.fetchall()
                if not faculty_rows:
                    return []

                cur.execute(
                    "SELECT faculty_id, evidence_kind, evidence_text "
                    "FROM faculty_research_evidence "
                    "WHERE snapshot_date = %s "
                    "ORDER BY faculty_id ASC, evidence_kind ASC, source_position ASC",
                    (snapshot_date,),
                )
                evidence_rows = cur.fetchall()

                cur.execute(
                    "SELECT fp.faculty_id, p.dblp_key, COALESCE(fp.source_metadata->>'$.title',p.title) AS title, COALESCE(JSON_VALUE(fp.source_metadata,'$.year' RETURNING UNSIGNED),p.publication_year) AS publication_year, COALESCE(fp.source_metadata->>'$.venue',p.venue) AS venue, COALESCE(fp.source_metadata->>'$.kind','legacy') AS kind "
                    "FROM faculty_publications AS fp "
                    "JOIN publications AS p ON p.snapshot_date = fp.snapshot_date AND p.dblp_key = fp.dblp_key "
                    "WHERE fp.snapshot_date = %s "
                    "ORDER BY fp.faculty_id ASC, publication_year DESC, p.dblp_key ASC",
                    (snapshot_date,),
                )
                pub_rows = cur.fetchall()
                revisions = self._load_revisions(cur, "cs")

            docs = _assemble_documents(snapshot_date, faculty_rows, evidence_rows, pub_rows)
            return apply_revisions_to_documents("cs", docs, revisions)
        finally:
            conn.close()

    def load_faculty_documents(self, snapshot_date: str, faculty_ids: list[str]) -> dict[str, FacultyDocument]:
        deduped = list(dict.fromkeys(fid for fid in faculty_ids if fid))
        if not deduped:
            return {}
        placeholders = ", ".join(["%s"] * len(deduped))
        params = (snapshot_date, *deduped)

        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT f.faculty_id, f.school_key, s.name_en AS school_name_en, "
                    "f.name, f.title, f.role_group "
                    "FROM faculty AS f "
                    "JOIN schools AS s ON s.snapshot_date = f.snapshot_date AND s.school_key = f.school_key "
                    f"WHERE f.snapshot_date = %s AND f.faculty_id IN ({placeholders})",
                    params,
                )
                faculty_rows = cur.fetchall()
                if not faculty_rows:
                    return {}

                cur.execute(
                    "SELECT faculty_id, evidence_kind, evidence_text "
                    "FROM faculty_research_evidence "
                    f"WHERE snapshot_date = %s AND faculty_id IN ({placeholders}) "
                    "ORDER BY faculty_id ASC, evidence_kind ASC, source_position ASC",
                    params,
                )
                evidence_rows = cur.fetchall()

                cur.execute(
                    "SELECT fp.faculty_id, p.dblp_key, COALESCE(fp.source_metadata->>'$.title',p.title) AS title, COALESCE(JSON_VALUE(fp.source_metadata,'$.year' RETURNING UNSIGNED),p.publication_year) AS publication_year, COALESCE(fp.source_metadata->>'$.venue',p.venue) AS venue, COALESCE(fp.source_metadata->>'$.kind','legacy') AS kind "
                    "FROM faculty_publications AS fp "
                    "JOIN publications AS p ON p.snapshot_date = fp.snapshot_date AND p.dblp_key = fp.dblp_key "
                    f"WHERE fp.snapshot_date = %s AND fp.faculty_id IN ({placeholders}) "
                    "ORDER BY fp.faculty_id ASC, publication_year DESC, p.dblp_key ASC",
                    params,
                )
                pub_rows = cur.fetchall()
                revisions = self._load_revisions(cur, "cs")

            docs = apply_revisions_to_documents("cs", _assemble_documents(snapshot_date, faculty_rows, evidence_rows, pub_rows), revisions)
            return {doc.faculty_id: doc for doc in docs}
        finally:
            conn.close()


def _assemble_documents(
    snapshot_date: str,
    faculty_rows: list[dict],
    evidence_rows: list[dict],
    pub_rows: list[dict],
) -> list[FacultyDocument]:
    topics_by_id: dict[str, list[str]] = {}
    statements_by_id: dict[str, list[str]] = {}
    for ev in evidence_rows:
        fid = ev["faculty_id"]
        kind = ev["evidence_kind"]
        text = " ".join(str(ev["evidence_text"] or "").split())
        if not text:
            continue
        if kind in {"official_topic", "paper_topic", "csrankings_area"}:
            topics_by_id.setdefault(fid, [])
            if text not in topics_by_id[fid]:
                topics_by_id[fid].append(text)
        else:
            statements_by_id.setdefault(fid, []).append(text)

    papers_by_id: dict[str, list[PaperRef]] = {}
    seen_keys: dict[str, set[str]] = {}
    for row in pub_rows:
        fid = row["faculty_id"]
        key = row["dblp_key"]
        seen = seen_keys.setdefault(fid, set())
        if key in seen:
            continue
        seen.add(key)
        papers_by_id.setdefault(fid, []).append(
            PaperRef(
                dblp_key=key,
                kind=row.get("kind", "legacy"),
                title=" ".join(str(row["title"] or "").split()),
                year=int(row["publication_year"]),
                venue=" ".join(str(row["venue"] or "").split()),
            )
        )

    docs: list[FacultyDocument] = []
    for row in faculty_rows:
        fid = row["faculty_id"]
        docs.append(
            FacultyDocument(
                snapshot_date=snapshot_date,
                faculty_id=fid,
                school_key=row["school_key"],
                school_name_en=row["school_name_en"],
                name=row["name"],
                title=row["title"] or "",
                role_group=row["role_group"] or "",
                topics=tuple(topics_by_id.get(fid, ())),
                statements=tuple(statements_by_id.get(fid, ())),
                papers=tuple(papers_by_id.get(fid, ())),
            )
        )
    return docs
