"""Check the cross-image subject contract without connecting to any service."""

import json
import re
import unittest
from pathlib import Path

from ai.app.subjects import ADAPTERS, selection
from data_update.subjects import PREFIXES, scheduled

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "backend/internal/subjects/subjects.json").read_bytes())


class SubjectContract(unittest.TestCase):
    def test_public_catalog_matches_worker_adapters(self):
        ids = [item["id"] for item in MANIFEST]
        self.assertEqual(list(ADAPTERS), ids)
        self.assertEqual(list(PREFIXES), ids)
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
        for item in MANIFEST:
            prefix = "" if item["id"] == "cs" else item["prefix"].lower() + "_"
            table = item["snapshots"]
            sql = ROOT / "database"
            schema = (sql / (prefix + "schema.sql")).read_text()
            self.assertRegex(schema, rf"CREATE TABLE IF NOT EXISTS `?{table}`?\s*\(")
            grants = (sql / (prefix + "roles.sql")).read_text()
            if prefix:
                grants += (sql / (prefix + "admin.sql")).read_text()
            for role in ("jl_api", "jl_ai", "jl_" + prefix + "import", "jl_admin"):
                self.assertRegex(grants, re.compile(rf"ON jiaoliu\.{table} TO [^;]*'{role}'", re.I))
