"""Check the cross-image subject onboarding contract and configuration consistency without connecting to any service."""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(ROOT))

from ai.app.subjects import ADAPTERS, selection
from data_update.subjects import PREFIXES, SUBJECTS, scheduled

MANIFEST = json.loads((ROOT / "backend/internal/subjects/subjects.json").read_bytes())


def parse_env_keys(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip()
    return values


class SubjectContract(unittest.TestCase):
    def test_public_catalog_matches_worker_adapters(self):
        ids = [item["id"] for item in MANIFEST]
        self.assertEqual(list(ADAPTERS), ids)
        self.assertEqual(list(PREFIXES), ids)
        self.assertEqual(list(SUBJECTS), ids)
        self.assertEqual(scheduled({}), tuple(ids))
        self.assertEqual(selection({}), (tuple(ids), tuple(s["id"] for s in MANIFEST if s["vectorDefault"])))
        self.assertEqual(len(set(PREFIXES.values())), len(ids))
        for item in MANIFEST:
            ident, prefix = item["id"], item["prefix"]
            self.assertEqual(ADAPTERS[ident], (prefix, item["vectorDefault"]))
            self.assertEqual(PREFIXES[ident], prefix)
            self.assertRegex(ident, r"^[a-z][a-z0-9_]+$")
            self.assertRegex(prefix, r"^[A-Z]+$")
            self.assertRegex(item["snapshots"], r"^[a-z_]+_snapshots$")
            if ident != "cs":
                self.assertFalse(item["vectorDefault"], "new uploads require explicit authorization")

    def test_each_snapshot_has_schema_and_restricted_grants(self):
        sql = ROOT / "database"
        governance_grants = (sql / "governance_roles.sql").read_text(encoding="utf-8")
        for role in ("jl_api", "jl_ai"):
            self.assertRegex(
                governance_grants,
                re.compile(rf"ON jiaoliu\.advisor_revisions TO [^;]*'{role}'", re.I),
            )
        for item in MANIFEST:
            prefix = "" if item["id"] == "cs" else item["prefix"].lower() + "_"
            table = item["snapshots"]
            schema = (sql / (prefix + "schema.sql")).read_text(encoding="utf-8")
            self.assertRegex(schema, rf"CREATE TABLE IF NOT EXISTS `?{table}`?\s*\(")
            grants = (sql / (prefix + "roles.sql")).read_text(encoding="utf-8")
            if prefix:
                grants += (sql / (prefix + "admin.sql")).read_text(encoding="utf-8")
            for role in ("jl_api", "jl_ai", "jl_" + prefix + "import", "jl_admin"):
                self.assertRegex(grants, re.compile(rf"ON jiaoliu\.{table} TO [^;]*'{role}'", re.I))
            import_role = "jl_import" if item["id"] == "cs" else f"jl_{prefix}import"
            self.assertRegex(
                governance_grants,
                re.compile(rf"ON jiaoliu\.ops_collection_events\s+TO [^;]*'{import_role}'", re.I),
            )

    def test_env_templates_and_admin_ui_stay_consistent_with_manifest(self):
        local_env = parse_env_keys(ROOT / ".env.example")
        prod_env = parse_env_keys(ROOT / "deploy/app.env.example")
        admin_local = parse_env_keys(ROOT / ".env.admin.example")
        admin_prod = parse_env_keys(ROOT / "deploy/admin.env.example")

        for env in (local_env, prod_env):
            self.assertIn("V2_DISCIPLINES", env)
            self.assertIn("FACULTY_SCHEDULE_SUBJECTS", env)
            self.assertIn("LEGACY_API_ENABLED", env)
            self.assertIn("V2_MATCHING_ENABLED", env)
            for item in MANIFEST:
                flag = f"{item['prefix']}_VECTOR_SYNC_ENABLED"
                self.assertIn(flag, env)
                self.assertEqual(env[flag].lower(), str(item["vectorDefault"]).lower())

        # Production defaults disable legacy v1 routes by default.
        self.assertEqual(prod_env["LEGACY_API_ENABLED"].lower(), "false")
        for required in ("ADMIN_DSN", "ADMIN_KEY", "SESSION_PASSWORD", "REVOCATION_REDIS_URL", "MAIL_KEYS"):
            self.assertIn(required, admin_local)
        for required in ("ADMIN_DSN", "ADMIN_KEY", "ADMIN_REDIS_URL", "REVOCATION_REDIS_URL", "MAIL_KEYS"):
            self.assertIn(required, admin_prod)

        maintenance_js = (ROOT / "admin/public/maintenance.js").read_text(encoding="utf-8")
        admin_js = (ROOT / "admin/public/admin.js").read_text(encoding="utf-8")
        for item in MANIFEST:
            ident = item["id"]
            self.assertRegex(maintenance_js, rf"\b{re.escape(ident)}\s*:")
            self.assertIn(f'value="{ident}"', admin_js)


if __name__ == "__main__":
    unittest.main()
