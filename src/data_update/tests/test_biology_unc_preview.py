import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from biology.unc_preview import build


class UNCPreviewTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "preview"
        self.pause = self.root / "paused.txt"
        self.pause.write_text("HTTP 403")
        self.record = dict(school_key="unc", name="Test Person", listing_detail="Professor",
                           directory_id="unc-bio-dir-0123456789abcdef", directory_tags=[],
                           source="https://bio.unc.edu/people/faculty/",
                           official_profile="https://bio.unc.edu/faculty-profile/test/")
        (self.root / "unc.jsonl").write_text(json.dumps(self.record))
        (self.root / "report.json").write_text('{"unc": 1}')

    @patch("requests.Session.request", side_effect=AssertionError("offline only"))
    def test_mismatched_page_never_supplies_profile_fields(self, request):
        (self.root / (self.record["directory_id"] + ".html")).write_text(
            '<h1 class="entry-title">Other Name</h1>')
        report = build(self.root, self.root, self.out)
        self.assertEqual((report["matched"], report["directory_only"]), (0, 1))
        row = json.loads((self.out / "unc/faculty.jsonl").read_text())
        self.assertEqual(row["profile_status"], "directory_only")
        self.assertEqual(row["current_appointment"]["source"], self.record["source"])
        self.assertIsNone(row["publication_summary"]["listed_count"])
        self.assertEqual(self.pause.read_text(), "HTTP 403")
        request.assert_not_called()

    def test_incomplete_directory_rejected(self):
        (self.root / "report.json").write_text('{"unc": 2}')
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            build(self.root, self.root, self.out)
        self.assertFalse(self.out.exists())
