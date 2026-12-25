"""Manual-only ranking update runner and database job queue consumer."""
from __future__ import annotations

import json
import logging
import os

from database import import_rankings as ir
from database.init_mysql import sql_value

from .providers import collect_ranking, default_fetch

LOG = logging.getLogger(__name__)


def ranking_mysql() -> tuple[list[str], dict[str, str]]:
    user = os.getenv("RANKING_MYSQL_USER") or os.getenv("IMPORT_MYSQL_USER") or os.getenv("MYSQL_USER", "jiaoliu")
    password = (
        os.getenv("RANKING_MYSQL_PASSWORD")
        or os.getenv("IMPORT_MYSQL_PASSWORD")
        or os.environ["MYSQL_PASSWORD"]
    )
    database = os.getenv("MYSQL_DATABASE", "jiaoliu")
    ca = os.getenv("MYSQL_SSL_CA")
    tls = ["--ssl-mode=VERIFY_IDENTITY", "--ssl-ca=" + ca] if ca else ["--ssl-mode=REQUIRED"]
    command = [
        os.getenv("MYSQL_CLIENT", "mysql"),
        "--no-defaults",
        "--default-character-set=utf8mb4",
        "--binary-mode",
        "--connect-timeout=10",
        "--protocol=TCP",
        *tls,
        "--host=" + os.getenv("MYSQL_HOST", "mysql"),
        "--port=" + os.getenv("MYSQL_PORT", "3306"),
        "--user=" + user,
        "--database=" + database,
    ]
    return command, {**os.environ, "MYSQL_PWD": password}


def run_manual(
    provider: str,
    discipline_id: str,
    edition_year: int,
    *,
    mode: str = "collect",
    csv_text: str | None = None,
    publish: bool = False,
    actor: str = "cli",
    fetcher=default_fetch,
    mysql_fn=ranking_mysql,
    only_known_schools: bool = True,
) -> dict:
    """Manually collect/import a ranking batch, stage it with diff, and optionally publish."""
    command, env = mysql_fn()
    db_aliases = ir.query_aliases(command, provider, discipline_id, env=env)
    bundle = collect_ranking(
        provider,
        discipline_id,
        edition_year,
        mode=mode,
        csv_text=csv_text,
        fetcher=fetcher,
        extra_aliases=db_aliases,
        only_known_schools=only_known_schools,
    )
    diff = ir.stage_to_mysql(command, bundle, publish=publish, actor=actor, env=env)
    LOG.info(
        "ranking %s %s %d %s (release=%s, rows=%d, diff=%s)",
        provider, discipline_id, edition_year, "published" if publish else "staged",
        bundle["release_id"][:12], len(bundle["rows"]), json.dumps(diff, ensure_ascii=False),
    )
    return {"releaseId": bundle["release_id"], "status": "published" if publish else "staged", "diff": diff}


def publish_release(release_id: str, *, actor: str = "cli", mysql_fn=ranking_mysql) -> None:
    command, env = mysql_fn()
    ir.publish_in_mysql(command, release_id, actor=actor, env=env)
    LOG.info("ranking release published: %s by %s", release_id[:12], actor)


def _claim_next_job(command: list[str], env: dict[str, str]) -> dict | None:
    sql = (
        "START TRANSACTION;\n"
        "SELECT id INTO @jid FROM ranking_update_jobs WHERE status = 'pending' ORDER BY id ASC LIMIT 1 FOR UPDATE SKIP LOCKED;\n"
        "UPDATE ranking_update_jobs SET status = 'running', started_at = NOW(), error_message = NULL WHERE id = @jid;\n"
        "SELECT JSON_OBJECT("
        "'id', id, 'provider', provider, 'discipline_id', discipline_id, 'edition_year', edition_year, "
        "'mode', mode, 'payload_csv', payload_csv"
        ") FROM ranking_update_jobs WHERE id = @jid;\n"
        "COMMIT;\n"
    )
    out = ir.run_mysql([*command, "--batch", "--skip-column-names"], lambda s: s.write(sql), env=env)
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    return None


def _fail_job(command: list[str], env: dict[str, str], job_id: int, message: str) -> None:
    cleaned = " ".join((message or "ranking job failed").split())[:250]
    sql = (
        f"UPDATE ranking_update_jobs SET status = 'failed', error_message = {sql_value(cleaned)}, "
        f"finished_at = NOW() WHERE id = {int(job_id)};\n"
    )
    ir.run_mysql(command, lambda s: s.write(sql), env=env)


def poll_once(*, fetcher=default_fetch, mysql_fn=ranking_mysql, only_known_schools: bool = True) -> dict | None:
    """Claim and process one admin-queued ranking job into a staged release for admin Diff approval."""
    command, env = mysql_fn()
    job = _claim_next_job(command, env)
    if job is None:
        return None
    job_id = int(job["id"])
    try:
        db_aliases = ir.query_aliases(command, job["provider"], job["discipline_id"], env=env)
        bundle = collect_ranking(
            job["provider"],
            job["discipline_id"],
            int(job["edition_year"]),
            mode=job["mode"],
            csv_text=job.get("payload_csv"),
            fetcher=fetcher,
            extra_aliases=db_aliases,
            only_known_schools=only_known_schools,
        )
        # Never auto-publish admin-queued jobs; stage so admin verifies Diff and confirms with 2FA.
        diff = ir.stage_to_mysql(command, bundle, job_id=job_id, publish=False, env=env)
        LOG.info("ranking job %d staged release %s (%s)", job_id, bundle["release_id"][:12], diff)
        return {"jobId": job_id, "releaseId": bundle["release_id"], "status": "staged", "diff": diff}
    except Exception as exc:
        LOG.exception("ranking job %d failed", job_id)
        _fail_job(command, env, job_id, str(exc))
        return {"jobId": job_id, "status": "failed", "error": str(exc)}
