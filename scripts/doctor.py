"""Read-only deployment preflight. Never log Compose models, commands or failed probes."""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass, field
import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
# Release archives place the application beside scripts/.
if (ROOT / "src/compose.yaml").is_file():
    ROOT = ROOT / "src"
sys.path.insert(0, str(ROOT))

from ai.app.config import load_settings
from data_update.subjects import PREFIXES, scheduled

SPECS = {s["id"]: s for s in json.loads((ROOT / "backend/internal/subjects/subjects.json").read_bytes())}
MYSQL_DSN = re.compile(r"([a-zA-Z0-9_.-]+):([^\r\n]+)@tcp\(([^()\s]+)\)/([a-zA-Z0-9_]+)(?:\?(.*))?")
PLACEHOLDER = re.compile(r"<[^>]*>|change-me|dev-insecure|replace-with|mock-password|^password$|^secret$", re.I)
SAFE_ENV = ("HOME", "PATH", "DOCKER_CONFIG", "XDG_RUNTIME_DIR", "DOCKER_HOST", "DOCKER_CONTEXT")


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)

    def require(self, condition, message):
        if not condition:
            self.errors.append(message)

    def warn(self, condition, message):
        if not condition:
            self.warnings.append(message)

    def show(self, *, as_json=False, strict=False):
        if as_json:
            print(json.dumps(vars(self), ensure_ascii=False))
        else:
            for kind, lines in [("INFO", self.info), ("WARN", self.warnings), ("FAIL", self.errors)]:
                for line in lines:
                    print(f"[{kind}] {line}")
            print(f"{len(self.errors)} errors, {len(self.warnings)} warnings")
        return int(bool(self.errors or (strict and self.warnings)))


def credential(report, value, label, production, minimum=1):
    if not value.strip() or any(c in value for c in ("\n", "\r", "\0")) or re.search(r"<[^>]*>", value):
        report.errors.append(f"Missing or invalid {label}")
    elif not secret(value, minimum):
        (report.errors if production else report.warnings).append(f"Replace development {label} for production")


def secret(value, length=1):
    return len(value.strip()) >= length and not PLACEHOLDER.search(value)


def key32(value):
    try:
        return len(base64.b64decode(value, validate=True)) == 32
    except ValueError:
        return False


def keyring(value):
    versions = set()
    for part in value.split(","):
        version, _, key = part.partition(":")
        if not 0 < len(version.encode()) <= 32 or version in versions or not key32(key):
            return False
        versions.add(version)
    return True


def url(value):
    try:
        parts = urlsplit(value)
        if parts.hostname and parts.port != 0 and not any(c.isspace() for c in value):
            return parts
    except ValueError:
        pass
    return urlsplit("")


def origin(value, secure):
    parts = url(value)
    return (parts.scheme in ({"https"} if secure else {"https", "http"})
            and parts.username is None and value == f"{parts.scheme}://{parts.netloc}")


def integer(value, low=1, high=2**31 - 1):
    try:
        return value.isascii() and value.isdecimal() and low <= int(value) <= high
    except ValueError:
        return False


def environment(services):
    return {k: {name: str(v or "") for name, v in service.get("environment", {}).items()}
            for k, service in services.items()}


@dataclass(frozen=True, repr=False)
class Login:
    user: str
    password: str
    address: str
    database: str


def check_sql_assets(report: Report) -> None:
    """Ensure all schema and least-privilege role SQL files exist on disk before deployment."""
    sql_dir = ROOT / "database"
    required = [
        "schema.sql", "mail_admin.sql", "roles.sql",
        "rankings_schema.sql", "rankings_roles.sql",
        "governance.sql", "governance_roles.sql",
    ]
    for subject, spec in SPECS.items():
        if subject == "cs":
            continue
        prefix = spec["prefix"].lower()
        required.extend([f"{prefix}_schema.sql", f"{prefix}_roles.sql", f"{prefix}_admin.sql"])
    for filename in required:
        path = sql_dir / filename
        report.require(path.is_file() and path.stat().st_size > 0, f"Missing SQL asset database/{filename}")


def database_logins(env, production, report):
    """Derive effective Compose logins, including per-subject overrides."""
    jobs = env["data-update"]
    target = (jobs.get("MYSQL_HOST", "") + ":" + jobs.get("MYSQL_PORT", "3306"),
              jobs.get("MYSQL_DATABASE", ""))
    report.require(target[1] == "jiaoliu", "MYSQL_DATABASE must match the SQL role scripts")
    if not production:
        report.require(target[0] == "mysql:3306" and env["mysql"].get("MYSQL_DATABASE") == target[1],
                       "Local clients must target the Compose MySQL database")
        credential(report, env["mysql"].get("MYSQL_ROOT_PASSWORD", ""), "MYSQL_ROOT_PASSWORD", production)
    logins = {}
    for service, key in (("backend", "MYSQL_DSN"), ("admin", "ADMIN_DSN"), ("mail-worker", "MAIL_DSN"),
                         ("ai", None), ("data-update", None)):
        if service not in env:
            continue
        cfg = env[service]
        dsn = cfg.get(key, "") if key else ""
        if key and (dsn or service != "backend" or production):
            match = MYSQL_DSN.fullmatch(dsn)
            if not match:
                report.errors.append(f"Invalid {service} {key}, expected user and password with tcp(host:port)/database")
                continue
            user, password, address, database, query = match.groups()
            if production:
                report.require(parse_qs(query or "", keep_blank_values=True).get("tls") == ["true"],
                               f"{service} requires MySQL tls=true")
        else:
            user, password = cfg.get("MYSQL_USER", ""), cfg.get("MYSQL_PASSWORD", "")
            address = cfg.get("MYSQL_HOST", "") + ":" + cfg.get("MYSQL_PORT", "3306")
            database = cfg.get("MYSQL_DATABASE", "")
            if production:
                report.require(cfg.get("MYSQL_SSL_CA"), f"{service} requires MYSQL_SSL_CA")
        logins[service] = Login(user, password, address, database)
    for subject, prefix in PREFIXES.items():
        if subject == "cs":
            continue
        user, password = jobs.get(prefix + "_MYSQL_USER", ""), jobs.get(prefix + "_MYSQL_PASSWORD", "")
        report.require(bool(user) == bool(password), f"Configure {prefix}_MYSQL_USER and password together")
        if user:
            logins[subject] = Login(user, password, *target)
    seen = {}
    for service, login in logins.items():
        report.require((login.address, login.database) == target, f"{service} MySQL endpoint or database differs")
        report.require(re.fullmatch(r"[a-zA-Z0-9_.-]+", login.user) and login.user != "root",
                       f"{service} needs a non-root MySQL login")
        credential(report, login.password, f"{service} MySQL password", production)
        if not production and login.user == env["mysql"].get("MYSQL_USER"):
            report.require(login.password == env["mysql"].get("MYSQL_PASSWORD"),
                           f"{service} password differs from the configured MySQL user")
        if login.user in seen:
            previous = seen[login.user]
            report.require(login.password == logins[previous].password,
                           f"{service} and {previous} use different passwords for the same MySQL user")
            (report.errors if production else report.warnings).append(
                f"Separate {service} and {previous} MySQL logins for production")
        seen[login.user] = service
    return logins


def check_subjects(env, logins, production, report):
    app, ai, jobs = env["backend"], env["ai"], env["data-update"]
    try:
        cfg = load_settings(ai)
        public = tuple(dict.fromkeys(s.strip().lower() for s in app.get("V2_DISCIPLINES", "").split(",") if s.strip()))
        report.require(public == cfg.disciplines, "V2_DISCIPLINES differs between backend and AI")
        report.info.append("Public subjects " + ", ".join(cfg.disciplines))
        report.require(cfg.max_upload_mb == int(app.get("AI_MAX_UPLOAD_MB", "")),
                       "AI_MAX_UPLOAD_MB differs between backend and AI")
        if cfg.vector_sync_enabled and cfg.vector_disciplines:
            report.warn(cfg.embedding_configured, "Vector sync has no configured embedding provider")
            report.warn(integer(ai.get("V2_EMBED_DAILY_DOCUMENTS", "")), "Vector sync has no daily embedding allowance")
            report.info.append("Automatic vector sync enabled for " + ", ".join(cfg.vector_disciplines))
        report.require(integer(ai.get("V2_EMBED_DAILY_DOCUMENTS", ""), 0), "Invalid V2_EMBED_DAILY_DOCUMENTS")
    except ValueError:
        report.errors.append("Invalid AI settings, subject IDs, vector switches or upload limits")
    try:
        active = scheduled(jobs)
        report.info.append("Scheduled subjects " + ", ".join(active))
        for subject in active:
            if production and subject != "cs":
                report.require(subject in logins, f"Provision the dedicated {subject} importer or remove it from scheduling")
        dt.datetime.strptime(jobs.get("FACULTY_SCHEDULE_TIME", ""), "%H:%M")
    except ValueError:
        report.errors.append("Invalid FACULTY_SCHEDULE_SUBJECTS or FACULTY_SCHEDULE_TIME")
    report.require(integer(jobs.get("FACULTY_INTERVAL_DAYS", "")), "Invalid FACULTY_INTERVAL_DAYS")
    report.warn(jobs.get("COLLECTION_METRICS") == "true", "Collector events disabled")
    report.warn(bool(jobs.get("OPENALEX_API_KEY")), "OPENALEX_API_KEY missing, publication requests may be limited")


def check_mail(env, production, report):
    app, mail = env["backend"], env["mail-worker"]
    keys = app.get("MAIL_KEYS", "")
    report.require(keyring(keys), "Invalid MAIL_KEYS, use versioned 32-byte base64 keys")
    for service in ("mail-worker", "admin"):
        if service not in env:
            continue
        cfg = env[service]
        report.require(cfg.get("MAIL_KEYS") == keys, f"{service} MAIL_KEYS differs from backend")
        report.require(cfg.get("LOCAL_ONLY") == ("false" if production else "true"), f"Check {service} LOCAL_ONLY")
    report.require(mail.get("APP_PUBLIC_ORIGIN") == app.get("APP_PUBLIC_ORIGIN"),
                   "APP_PUBLIC_ORIGIN differs between mail and backend")
    live = mail.get("MAIL_LIVE")
    report.require(live == ("true" if production else "false"), "Check MAIL_LIVE against the selected deployment mode")
    if live == "true":
        if mail.get("MAIL_API_URL"):
            target = url(mail["MAIL_API_URL"])
            report.require(target.scheme == "https" and target.username is None and secret(mail.get("MAIL_API_TOKEN", "")),
                           "Configure HTTPS mail API and token")
        else:
            report.require(mail.get("SMTP_USER") and secret(mail.get("SMTP_PASSWORD", ""))
                           and url("//" + mail.get("SMTP_ADDR", "")).port, "Configure SMTP address, user and password")
    for key in ("MAIL_NOTIFY", "MAIL_SUPPORT"):
        report.require(re.fullmatch(r"[^\s@]+@[^\s@]+", mail.get(key, "")), f"Invalid {key}")
    if mail.get("MAIL_WEBHOOK_SECRET"):
        report.require(secret(mail["MAIL_WEBHOOK_SECRET"], 32), "Invalid MAIL_WEBHOOK_SECRET")


def check_redis(env, production, report):
    app = env["backend"]
    primary = app.get("REDIS_ADDR") or app.get("REDIS_HOST", "") + ":" + app.get("REDIS_PORT", "")
    credential(report, app.get("REDIS_PASSWORD", ""), "REDIS_PASSWORD", production)
    if production:
        report.require(app.get("REDIS_TLS") == "true", "Production Redis requires TLS")
    else:
        report.require(primary == "redis:6379" and app.get("REDIS_PASSWORD") == env["redis"].get("REDIS_PASSWORD"),
                       "Backend Redis endpoint or password differs from local Redis")
    if app.get("RESULT_REDIS_ADDR") or app.get("RESULT_REDIS_PASSWORD"):
        report.require(app.get("RESULT_REDIS_ADDR"), "RESULT_REDIS_PASSWORD has no associated address")
        report.require(app.get("RESULT_REDIS_ADDR") != primary and secret(app.get("RESULT_REDIS_PASSWORD", "")),
                       "Result cache requires an independent endpoint and password")
    if "admin" not in env:
        return
    admin = env["admin"]
    revoke = url(admin.get("REVOCATION_REDIS_URL", ""))
    sessions = url(admin.get("ADMIN_REDIS_URL", ""))
    for name, endpoint in (("REVOCATION_REDIS_URL", revoke), ("ADMIN_REDIS_URL", sessions)):
        report.require(endpoint.scheme == ("rediss" if production else "redis") and secret(unquote(endpoint.password or ""))
                       and not endpoint.query and not endpoint.fragment, f"Check {name} credentials and transport")
    report.require(revoke.username == "jl_revoke" and f"{revoke.hostname}:{revoke.port or 6379}" == primary
                   and (revoke.path.strip("/") or "0") == app.get("REDIS_DB", "0"),
                   "Revocation account must target the application Redis database")
    report.require((sessions.hostname, sessions.port or 6379) != (revoke.hostname, revoke.port or 6379),
                   "Admin sessions must use a separate Redis server")
    if not production:
        report.require(unquote(revoke.password or "") == env["redis"].get("REVOCATION_PASSWORD"),
                       "REVOCATION_REDIS_URL password differs from REVOCATION_PASSWORD")
        report.require(sessions.hostname == "sessions" and unquote(sessions.password or "") == env["sessions"].get("SESSION_PASSWORD"),
                       "ADMIN_REDIS_URL differs from the local sessions service")


def check_timeouts(app, ai, report):
    ai_timeout_raw = app.get("AI_SERVICE_TIMEOUT_SECONDS", "")
    llm_timeout_raw = ai.get("LLM_TIMEOUT_SECONDS", "")
    if integer(ai_timeout_raw, 1, 60):
        ai_timeout = int(ai_timeout_raw)
        report.warn(ai_timeout <= 25, "Keep AI_SERVICE_TIMEOUT_SECONDS <= 25 so backend fallback completes before browser 30s timeout")
        if llm_timeout_raw:
            report.require(integer(llm_timeout_raw, 1, 60), "Invalid LLM_TIMEOUT_SECONDS")
            if integer(llm_timeout_raw, 1, 60):
                report.warn(int(llm_timeout_raw) < ai_timeout,
                            "Keep LLM_TIMEOUT_SECONDS below AI_SERVICE_TIMEOUT_SECONDS for clean AI degradation")


def check_services(services, production, report):
    env = environment(services)
    required = {"backend", "ai", "nginx", "data-update", "mail-worker", "admin", "gateway"}
    if not production:
        required.update({"mysql", "redis", "sessions", "mailpit"})
    if required - services.keys():
        report.errors.append("Compose services missing " + ", ".join(sorted(required - services.keys())))
        return {}
    app, ai, admin = env["backend"], env["ai"], env["admin"]
    for name in ("backend", "ai", "admin", "mail-worker"):
        report.require(env[name].get("APP_ENV") == ("production" if production else "development"), f"Check {name} APP_ENV")
    for service, cfg in services.items():
        for port in cfg.get("ports", []):
            if service not in {"nginx", "gateway", "mailpit"}:
                report.errors.append("Internal service publishes a host port")
            elif service == "mailpit" or not production:
                report.require(port.get("host_ip") in {"127.0.0.1", "::1"}, f"{service} must bind to loopback locally")
            else:
                try:
                    address = ipaddress.ip_address(port.get("host_ip", ""))
                    report.require(not address.is_unspecified and str(port.get("published")) == "443",
                                   f"Check {service} IP and HTTPS port")
                    if service == "gateway":
                        report.require(address.is_private, "Bind admin gateway to a private VPN address")
                except ValueError:
                    report.errors.append(f"Invalid {service} IP")
    for name in ("LEGACY_API_ENABLED", "V2_MATCHING_ENABLED"):
        report.require(app.get(name, "").lower() in {"true", "false"}, f"Invalid {name}")
    for name, minimum, maximum in (("AI_SERVICE_TIMEOUT_SECONDS", 1, 60), ("AI_MAX_IN_FLIGHT", 1, 128),
                                    ("JWT_ACCESS_TTL_MINUTES", 1, 525600), ("MAIL_DAILY_LIMIT", 1, 2**31-1),
                                    ("RATE_LIMIT_GENERATION_PER_MIN", 1, 2**31-1), ("RATE_LIMIT_AUTH_PER_MIN", 1, 2**31-1),
                                    ("AI_QUOTA_TIER1_DAILY", 1, 2**31-1), ("AI_QUOTA_TIER2_DAILY", 1, 2**31-1)):
        report.require(integer(app.get(name, ""), minimum, maximum), f"Invalid {name}")
    check_timeouts(app, ai, report)
    credential(report, app.get("JWT_SECRET", ""), "JWT_SECRET", production, 32)
    credential(report, app.get("INTERNAL_API_TOKEN", ""), "INTERNAL_API_TOKEN", production, 16)
    report.require(app.get("INTERNAL_API_TOKEN") == ai.get("INTERNAL_API_TOKEN"),
                   "INTERNAL_API_TOKEN differs between backend and AI")
    report.require(app.get("JWT_SECRET") != app.get("INTERNAL_API_TOKEN"), "Use distinct JWT and AI credentials")
    provider = app.get("CAPTCHA_PROVIDER", "recaptcha")
    report.require(provider in ("recaptcha", "image"), "Invalid CAPTCHA_PROVIDER")
    if provider == "recaptcha":
        for name in ("RECAPTCHA_SITE_KEY", "RECAPTCHA_SECRET_KEY"):
            report.require(secret(app.get(name, "")), f"Set {name} to enable account access")
        report.require(app.get("RECAPTCHA_SITE_KEY") != app.get("RECAPTCHA_SECRET_KEY"), "Use distinct reCAPTCHA keys")
    report.require(key32(admin.get("ADMIN_KEY", "")) and admin.get("ADMIN_KEY") not in app.get("MAIL_KEYS", ""),
                   "Set a dedicated base64 ADMIN_KEY")
    report.require(admin.get("MAIL_DAILY_LIMIT") == app.get("MAIL_DAILY_LIMIT"), "MAIL_DAILY_LIMIT differs across services")
    public = app.get("APP_PUBLIC_ORIGIN", "")
    ops = admin.get("ADMIN_PUBLIC_ORIGIN", "")
    report.require(origin(public, production) and url(public).hostname in env["nginx"].get("APP_EDGE_HOSTS", "").split(),
                   "APP_PUBLIC_ORIGIN must match the public gateway")
    report.require(origin(ops, True) and url(ops).hostname == env["gateway"].get("ADMIN_HOST")
                   and url(ops).hostname != url(public).hostname,
                   "Use a separate HTTPS ADMIN_PUBLIC_ORIGIN matching ADMIN_HOST")
    for name in ("backend", "nginx"):
        check = " ".join(services[name].get("healthcheck", {}).get("test", []))
        header = re.search(r"""Host:\s+([^'"\s]+)""", check)
        report.require(header and header[1] == url(public).netloc, f"{name} APP_HEALTH_HOST must match APP_PUBLIC_ORIGIN")
    logins = database_logins(env, production, report)
    check_subjects(env, logins, production, report)
    check_mail(env, production, report)
    check_redis(env, production, report)
    return logins


def run(command, *, data=None):
    """Keep secrets in captured pipes and suppress diagnostics that may echo .env input."""
    try:
        result = subprocess.run(command, env={k: os.environ[k] for k in SAFE_ENV if k in os.environ},
                                cwd=ROOT, input=data, capture_output=True, timeout=20, text=True)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def render(command, label, report):
    try:
        return json.loads(run([*command, "config", "--format", "json"]) or "{}")["services"]
    except (ValueError, KeyError, TypeError):
        report.errors.append(f"Cannot render {label} Compose configuration. Check files and required variables")
        return {}


def running(command, services, label, report):
    raw = run([*command, "ps", "--format", "json"])
    try:
        if not raw:
            raise ValueError
        rows = json.loads(raw) if raw.lstrip().startswith("[") else [json.loads(line) for line in raw.splitlines()]
        live = {row["Service"] for row in rows
                if row["State"] == "running" and row.get("Health", "") in ("", "healthy")}
        for name in sorted(services):
            if name in {"backend", "ai", "nginx", "data-update", "mail-worker", "mailpit",
                        "mysql", "redis", "gateway", "admin", "sessions"}:
                report.require(name in live, f"{name} missing or unhealthy")
        return live
    except (ValueError, KeyError, TypeError):
        report.errors.append(f"Cannot read status for {label}. Check Docker daemon and project name")
        return set()


def mysql_probe(command, login, statements):
    # Database and role arguments are passed as separate arguments. stdin contains
    # the password on its first line and only fixed, read-only SQL after that.
    if (login.address != "mysql:3306" or login.database != "jiaoliu" or
            not re.fullmatch(r"[a-zA-Z0-9_.-]+", login.user) or login.user == "root" or
            not login.password or re.search(r"[\r\n\0]", login.password)):
        return None
    shell = ('IFS= read -r MYSQL_PWD; export MYSQL_PWD; exec mysql --no-defaults --connect-timeout=5 '
             '--protocol=TCP --ssl-mode=REQUIRED --host=mysql --user="$1" --batch --skip-column-names jiaoliu')
    return run([*command, "exec", "-T", "mysql", "sh", "-ec", shell, "doctor", login.user],
               data=login.password + "\nSTART TRANSACTION READ ONLY;\n" + statements + "\nROLLBACK;\n")


def local_redis_probe(command, password: str, report: Report) -> None:
    if not password or re.search(r"[\r\n\0]", password):
        return
    shell = 'IFS= read -r REDISCLI_AUTH; export REDISCLI_AUTH; exec redis-cli --raw CONFIG GET maxmemory-policy'
    out = run([*command, "exec", "-T", "redis", "sh", "-ec", shell], data=password + "\n")
    if out is None:
        report.warnings.append("Could not inspect local Redis maxmemory-policy")
    else:
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        report.require("noeviction" in lines, "Application Redis must enforce maxmemory-policy noeviction")


def local_database(command, logins, report):
    checks = {
        "backend": "SELECT public_id FROM users LIMIT 0; SELECT email FROM pending_registrations LIMIT 0; SELECT domain FROM campus_domains LIMIT 0;",
        "mail-worker": "SELECT id FROM mail_outbox LIMIT 0; SELECT email FROM pending_registrations LIMIT 0;",
        "admin": "SELECT name FROM jl_management.admin_accounts LIMIT 0; SELECT id FROM mail_outbox LIMIT 0; SELECT domain FROM campus_domains LIMIT 0;",
        "data-update": "SELECT snapshot_date FROM faculty_snapshots LIMIT 0;",
        "ai": "SELECT snapshot_date FROM faculty_snapshots LIMIT 0;",
    }
    governance = {
        "backend": "SELECT appointment_id,revision,decision FROM advisor_revisions LIMIT 0; SELECT bucket FROM ops_http_windows LIMIT 0; SELECT release_id FROM ranking_releases LIMIT 0;",
        "admin": "SELECT reason FROM advisor_revisions LIMIT 0; SELECT bucket FROM ops_http_windows LIMIT 0; SELECT phase FROM ops_collection_events LIMIT 0; SELECT id FROM ranking_update_jobs LIMIT 0;",
        "ai": "SELECT appointment_id,revision,decision FROM advisor_revisions LIMIT 0;",
    }
    for name, login in logins.items():
        sql = checks.get(name)
        if name in SPECS and re.fullmatch(r"[a-z_]+", SPECS[name]["snapshots"]):
            sql = f"SELECT snapshot_id FROM {SPECS[name]['snapshots']} LIMIT 0;"
        if not sql:
            continue
        if mysql_probe(command, login, sql) is None:
            report.errors.append(f"{name} cannot log in or read core tables. Check password, schema and default roles")
            continue
        report.info.append(f"{name} MySQL login and core reads passed")
        if name in governance:
            report.require(mysql_probe(command, login, governance[name]) is not None,
                           f"{name} cannot read governance or ranking tables. Check governance.sql, rankings_schema.sql and role grants")
        if name == "backend":
            for subject, spec in SPECS.items():
                table = spec["snapshots"]
                if not re.fullmatch(r"[a-z_]+", table):
                    raise ValueError("invalid manifest table")
                col = "snapshot_date" if subject == "cs" else "snapshot_id"
                rows = mysql_probe(command, login, f"SELECT COUNT({col}) FROM {table};")
                if rows is None or not rows.strip().isdecimal():
                    report.errors.append(f"Backend cannot read {subject} snapshots")
                else:
                    report.info.append(f"{subject} snapshots {int(rows)}")
                    report.warn(int(rows) > 0, f"{subject} has no published snapshots")


def check_certs(services, production, report):
    for service in (("gateway", "nginx") if production else ("gateway",)):
        directory = next((v["source"] for v in services[service].get("volumes", [])
                          if v["target"] == "/certs" and v.get("read_only")), None)
        if not directory or not all((Path(directory) / file).is_file() for file in ("fullchain.pem", "privkey.pem")):
            report.errors.append(f"{service} needs a read-only certificate and key mount")
            continue
        if run(["openssl", "x509", "-in", str(Path(directory) / "fullchain.pem"), "-noout", "-checkend", "604800"]) is None:
            report.warnings.append(f"Check {service} certificate validity for the next 7 days or install openssl")
    if production:
        report.require(Path("/etc/jiaoliu/ca.pem").is_file(), "Missing production CA bundle")


def probe_gateway(command, service, assets, report):
    report.require(run([*command, "exec", "-T", service, "nginx", "-t"]) is not None,
                   f"{service} nginx configuration test failed")
    # nginx -t runs as root. The worker must also be able to read the mounted
    # public site or the admin assets copied from the build context.
    check = 'cd /usr/share/nginx/html; for file do test -s "$file"; test -r "$file"; done'
    result = run([*command, "exec", "-T", "-u", "nginx", service, "sh", "-ec", check, "sh",
                  "index.html", "assets/logo.svg", *assets])
    report.require(result is not None, f"{service} worker cannot read all required static assets")


def probe_live_endpoints(app_cmd, ops_cmd, services, management, live_app, live_ops, prod, report):
    env_app = environment(services)
    env_ops = environment(management)
    if "backend" in live_app:
        host = url(env_app["backend"].get("APP_PUBLIC_ORIGIN", "")).netloc
        for route in ("/readyz", "/api/v2/health"):
            result = run([*app_cmd, "exec", "-T", "backend", "wget", "-qO-", "--header=Host: " + host,
                          "http://127.0.0.1:8080" + route])
            report.require(result is not None, f"Backend probe failed for {route}")
    if "ai" in live_app:
        ai_probe = run([*app_cmd, "exec", "-T", "ai", "python", "-c",
                        "import json,urllib.request; d=json.loads(urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3).read()); assert d['data']['status']=='ok'"])
        report.require(ai_probe is not None, "AI /healthz probe failed")
    if "nginx" in live_app:
        probe_gateway(app_cmd, "nginx", ["404.html", "app.css", "api-client.js", "workspace.js", "app.js"], report)
    if "admin" in live_ops:
        admin_host = url(env_ops["admin"].get("ADMIN_PUBLIC_ORIGIN", "")).netloc
        admin_probe = run([*ops_cmd, "exec", "-T", "admin", "wget", "-qO-", "--header=Host: " + admin_host,
                           "http://127.0.0.1:8080/healthz"])
        report.require(admin_probe is not None, "Admin /healthz probe failed")
    if "gateway" in live_ops:
        probe_gateway(ops_cmd, "gateway", ["admin.css", "admin.js", "maintenance.js", "runtime.js"], report)
    if not prod and "redis" in live_app:
        local_redis_probe(app_cmd, env_app.get("redis", {}).get("REDIS_PASSWORD", ""), report)


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production", action="store_true", help="check the deploy overlays and private TLS settings")
    parser.add_argument("--app-env", type=Path, help="default .env or /etc/jiaoliu/app.env")
    parser.add_argument("--mail-env", type=Path, help="default .env.mail locally, combined with --app-env in production")
    parser.add_argument("--admin-env", type=Path, help="default .env.admin or /etc/jiaoliu/admin.env")
    parser.add_argument("--app-overlay", action="append", default=[], help="additional application Compose file, in order")
    parser.add_argument("--admin-overlay", action="append", default=[], help="additional admin Compose file, in order")
    parser.add_argument("--live", action="store_true", help="also check running containers and local MySQL read grants")
    parser.add_argument("--strict", action="store_true", help="fail on warnings as well as errors")
    parser.add_argument("--json", action="store_true", help="print only redacted JSON")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    report = Report()
    check_sql_assets(report)
    prod = args.production
    app_env = args.app_env or ROOT / ("/etc/jiaoliu/app.env" if prod else ".env")
    mail_env = args.mail_env or (None if prod else ROOT / ".env.mail")
    admin_env = args.admin_env or ROOT / ("/etc/jiaoliu/admin.env" if prod else ".env.admin")
    for label, path in (("application", app_env), ("mail", mail_env), ("admin", admin_env)):
        if path:
            try:
                report.warn(not path.stat().st_mode & 0o077, f"Restrict {label} environment file to its owner")
            except OSError:
                report.errors.append(f"Missing {label} environment file")
    if report.errors:
        return report.show(as_json=args.json, strict=args.strict)
    app = ["docker", "compose", "--env-file", str(app_env.resolve())]
    if mail_env:
        app += ["--env-file", str(mail_env.resolve())]
    app += ["-f", "compose.app.yaml" if prod else "compose.yaml", "-f", "compose.mail.yaml"]
    app += ["-f", "deploy/app.yaml"] if prod else ["--profile", "capture"]
    ops = ["docker", "compose", "--env-file", str(admin_env.resolve()), "-f", "compose.admin.yaml",
           "-f", "deploy/admin.yaml" if prod else "compose.admin.local.yaml"]
    if prod:
        app += ["-p", "jl-prod"]
        ops += ["-p", "jl-ops"]
    for command, extras in ((app, args.app_overlay), (ops, args.admin_overlay)):
        for extra in extras:
            command += ["-f", extra]
    services = render(app, "application", report)
    management = render(ops, "admin", report)
    if services and management:
        report.require(not set(services).intersection(management), "Compose projects contain overlapping services")
        logins = check_services({**services, **management}, prod, report)
        if args.live:
            check_certs({**services, **management}, prod, report)
            live_app = running(app, services, "application", report)
            live_ops = running(ops, management, "admin", report)
            probe_live_endpoints(app, ops, services, management, live_app, live_ops, prod, report)
            if not prod and "mysql" in live_app:
                local_database(app, logins, report)
            if prod:
                report.info.append("Remote database grants require verification on the database host")
    return report.show(as_json=args.json, strict=args.strict)


if __name__ == "__main__":
    sys.exit(main())
