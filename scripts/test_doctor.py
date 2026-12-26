"""Synthetic preflight checks. Rendering Compose files needs the CLI, never a daemon."""

import base64
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import doctor

SENSITIVE = "canary.secret.do.not.print"
KEY = base64.b64encode(b"m" * 32).decode()


class Checks(unittest.TestCase):
    def test_gateway_requires_readable_assets_even_if_nginx_config_passes(self):
        report = doctor.Report()
        with patch.object(doctor, "run", side_effect=["", None]) as run:
            doctor.probe_gateway(["docker", "compose"], "gateway", ["admin.js"], report)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-u") + 1], "nginx")
        self.assertEqual(command[-3:], ["index.html", "assets/logo.svg", "admin.js"])
        self.assertEqual(report.errors, ["gateway worker cannot read all required static assets"])

    def test_key_validation_and_rotation(self):
        self.assertTrue(doctor.keyring(f"v2:{KEY},v1:{KEY}"))
        for bad in ("v1:", "v1: ", "no-key", f"v1:{KEY},v1:{KEY}", ":bad", "v1:YWJj"):
            self.assertFalse(doctor.keyring(bad))

    def test_bad_password_and_unknown_subject_do_not_leak(self):
        env = {"mysql": {"MYSQL_ROOT_PASSWORD": SENSITIVE, "MYSQL_DATABASE": "jiaoliu",
                         "MYSQL_USER": "admin", "MYSQL_PASSWORD": "other"},
               "data-update": {"MYSQL_USER": "ops", "MYSQL_PASSWORD": SENSITIVE, "MYSQL_HOST": "mysql",
                               "MYSQL_DATABASE": "jiaoliu", "FACULTY_SCHEDULE_SUBJECTS": SENSITIVE},
               "admin": {"ADMIN_DSN": f"admin:{SENSITIVE}@tcp(mysql:3306)/jiaoliu"},
               "ai": {"V2_DISCIPLINES": SENSITIVE}, "backend": {"V2_DISCIPLINES": SENSITIVE}}
        report = doctor.Report()
        logins = doctor.database_logins(env, False, report)
        doctor.check_subjects(env, logins, False, report)
        self.assertIn("admin password differs", str(report.errors))
        self.assertIn("Invalid AI settings", str(report.errors))
        self.assertIn("FACULTY_SCHEDULE_SUBJECTS", str(report.errors))
        self.assertNotIn(SENSITIVE, str(report))
        self.assertNotIn(SENSITIVE, str(logins))

    def test_docker_failures_hide_diagnostics_and_do_not_use_shell_environment(self):
        for error in (subprocess.CompletedProcess([], 1, stdout=SENSITIVE, stderr=SENSITIVE),
                      subprocess.CompletedProcess([], 0, stdout=SENSITIVE),
                      subprocess.TimeoutExpired([SENSITIVE], 1)):
            def failure(args, **kwargs):
                self.assertNotIn("MYSQL_DSN", kwargs["env"])
                if isinstance(error, Exception):
                    raise error
                return error
            with patch.dict(os.environ, MYSQL_DSN=SENSITIVE), patch.object(doctor.subprocess, "run", failure):
                report = doctor.Report()
                self.assertEqual(doctor.render(["docker", "compose"], "application", report), {})
                self.assertTrue(report.errors)
                self.assertNotIn(SENSITIVE, str(report))

    def test_live_mysql_probe_never_puts_password_in_argv(self):
        def capture(command, *, data):
            self.assertNotIn(SENSITIVE, repr(command))
            self.assertTrue(data.startswith(SENSITIVE + "\nSTART TRANSACTION READ ONLY;"))
            self.assertTrue(data.endswith("ROLLBACK;\n"))
            self.assertNotRegex(data, r"(?i)\b(?:create|insert|update|delete|grant|alter|drop)\b")
            return "1\n" if "COUNT(" in data else ""
        report = doctor.Report()
        login = doctor.Login("api", SENSITIVE, "mysql:3306", "jiaoliu")
        with patch.object(doctor, "run", side_effect=capture) as spy:
            doctor.local_database(["docker", "compose"], {"backend": login}, report)
            self.assertFalse(report.errors)
            self.assertEqual(spy.call_count, 6)
            bad = doctor.Login("root", SENSITIVE + "\n", "mysql:3306", "jiaoliu")
            self.assertIsNone(doctor.mysql_probe([], bad, "SELECT 1"))
            self.assertEqual(spy.call_count, 6)

    def test_healthcheck_fails_for_restarting_service_and_supports_ndjson(self):
        report = doctor.Report()
        rows = [{"Service": "backend", "State": "running", "Health": "healthy"},
                {"Service": "mysql", "State": "restarting", "Health": "", "Command": SENSITIVE}]
        for raw in (json.dumps(rows), "\n".join(map(json.dumps, rows))):
            with patch.object(doctor, "run", return_value=raw):
                self.assertEqual(doctor.running([], ["backend", "mysql"], "services", report), {"backend"})
        self.assertEqual(len(report.errors), 2)
        self.assertNotIn(SENSITIVE, str(report))

    def test_production_compose_templates_and_invalid_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def make(name, credentials):
                template = (doctor.ROOT / "deploy" / f"{name}.env.example").read_text()
                dest = root / f"{name}.env"
                lines = []
                for line in template.splitlines():
                    key = line.partition("=")[0]
                    lines.append(f"{key}={credentials[key]}" if key in credentials else line)
                dest.write_text("\n".join(lines) + "\n")
                dest.chmod(0o600)
                return dest

            app = make("app", dict(
                JWT_SECRET="x" * 32, INTERNAL_API_TOKEN=SENSITIVE, MAIL_KEYS="v1:" + KEY,
                APP_MYSQL_DSN=f"app_svc:{SENSITIVE}@tcp(db.internal.example.org:3306)/jiaoliu?tls=true",
                MAIL_DSN=f"mail_svc:{SENSITIVE}@tcp(db.internal.example.org:3306)/jiaoliu?tls=true",
                SMTP_USER="test", SMTP_PASSWORD=SENSITIVE, AI_MYSQL_PASSWORD=SENSITIVE, REDIS_PASSWORD=SENSITIVE,
                IMPORT_MYSQL_PASSWORD=SENSITIVE, MATH_MYSQL_PASSWORD=SENSITIVE, RECAPTCHA_SITE_KEY="site",
                RECAPTCHA_SECRET_KEY=SENSITIVE, OPENALEX_API_KEY=SENSITIVE))
            ops = make("admin", dict(
                ADMIN_KEY=base64.b64encode(b"a" * 32).decode(), MAIL_KEYS="v1:" + KEY,
                ADMIN_REDIS_URL=f"rediss://:{SENSITIVE}@sessions.internal.example.org:6379/0",
                REVOCATION_REDIS_URL=f"rediss://jl_revoke:{SENSITIVE}@cache.internal.example.org:6379/0",
                ADMIN_DSN=f"admin_svc:{SENSITIVE}@tcp(db.internal.example.org:3306)/jiaoliu?tls=true"))
            args = ["--production", "--json", "--strict", "--app-env", str(app), "--admin-env", str(ops)]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                status = doctor.main(args)
            self.assertNotIn(SENSITIVE, out.getvalue())
            self.assertEqual(status, 0, out.getvalue())
            app.write_text(app.read_text().replace("CAPTCHA_PROVIDER=recaptcha", "CAPTCHA_PROVIDER=image")
                           .replace("RECAPTCHA_SITE_KEY=site", "RECAPTCHA_SITE_KEY=")
                           .replace("RECAPTCHA_SECRET_KEY=" + SENSITIVE, "RECAPTCHA_SECRET_KEY="))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(doctor.main(args), 0, out.getvalue())
            ops.write_text(ops.read_text().replace("?tls=true", "?tls=skip-verify")
                           .replace("v1:" + KEY, "v2:" + KEY).replace("10.8.0.1", "0.0.0.0"))
            app.write_text(app.read_text().replace("V2_DISCIPLINES=cs,math", "V2_DISCIPLINES=unknown")
                           .replace("MATH_MYSQL_PASSWORD=" + SENSITIVE, "MATH_MYSQL_PASSWORD="))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(doctor.main(args), 1)
            self.assertNotIn(SENSITIVE, out.getvalue())
            errors = str(json.loads(out.getvalue())["errors"])
            for name in ("tls=true", "MAIL_KEYS", "gateway", "AI settings", "MATH_MYSQL"):
                self.assertIn(name, errors)

    def test_timeout_hierarchy_and_redis_noeviction_probes(self):
        report = doctor.Report()
        doctor.check_sql_assets(report)
        self.assertFalse(report.errors, report.errors)

        doctor.check_timeouts({"AI_SERVICE_TIMEOUT_SECONDS": "28"}, {"LLM_TIMEOUT_SECONDS": "28"}, report)
        self.assertEqual(len(report.warnings), 2)
        self.assertIn("<= 25", report.warnings[0])
        self.assertIn("LLM_TIMEOUT_SECONDS", report.warnings[1])

        def fake_redis(command, *, data=None):
            self.assertNotIn(SENSITIVE, repr(command))
            self.assertEqual(data, SENSITIVE + "\n")
            return "maxmemory-policy\nallkeys-lru\n"

        redis_report = doctor.Report()
        with patch.object(doctor, "run", side_effect=fake_redis):
            doctor.local_redis_probe(["docker", "compose"], SENSITIVE, redis_report)
        self.assertIn("noeviction", str(redis_report.errors))
        self.assertNotIn(SENSITIVE, str(redis_report))
