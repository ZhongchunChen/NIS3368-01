"""Source bundles must be reproducible and isolated from local deployment state."""
import hashlib
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.check_repo_hygiene import ALLOWED_EXAMPLES, forbidden
from scripts.package_release import REQUIRED, bundle, runtime_file


class Release(TestCase):
    def test_secrets_and_private_overrides_are_not_delivery_files(self):
        for name in (".env", ".env.admin.local", "deploy/app.env", "deploy/admin.env.previous",
                     "deploy/backend.key", "admin/certs/export.json", "docs/README.md", "docs/A.TEX",
                     "faculty_data/cs.json", "compose.admin.override.yaml", "compose.override.yaml"):
            with self.subTest(name=name):
                self.assertTrue(forbidden(name))
                self.assertFalse(runtime_file(name))
        for name in ALLOWED_EXAMPLES:
            self.assertFalse(forbidden(name))
            self.assertTrue(runtime_file(name))
        for name in ("backend/internal/../secret.go", "data_update/a\nb.py", "data_update/local.sqlite",
                     "database/mock/seed.sql", "data_update/tests/file.py", "frontend/public/a.map",
                     "backend/pkg/fixture_test.go", "database/test_bio.py", "backend/README.md"):
            self.assertFalse(runtime_file(name), name)

    def test_reproducible_archive_with_required_runtime_files(self):
        with TemporaryDirectory() as tmp:
            first = bundle(Path(tmp) / "first")
            second = bundle(Path(tmp) / "second")
            self.assertEqual(first.read_bytes(), second.read_bytes())
            checksum = first.with_name(first.name + ".sha256").read_text().strip()
            self.assertEqual(checksum, f"{hashlib.sha256(first.read_bytes()).hexdigest()}  {first.name}")
            prefix = first.name.removesuffix(".tar.gz") + "/"
            with tarfile.open(first) as archive:
                files = {member.name.removeprefix(prefix) for member in archive if member.isfile()}
                self.assertTrue(REQUIRED <= files)
                self.assertTrue(all(runtime_file(name) for name in files))
                self.assertIn("data_update/biology/urls.json", files)
                self.assertIn("frontend/public/app.js", files)
                self.assertIn("admin/public/runtime.js", files)
                self.assertIn("ai/app/config.py", files)
                self.assertTrue(archive.getmember(prefix + "data_update/refresh-faculty").mode & 0o111)
