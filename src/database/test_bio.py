import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

from database.import_bio import FACET_VALUES, audit, insert, load, verify
from database.init_mysql import load_snapshot

ROOT = Path(__file__).parent


def write_pilot_batch(root, day="2026-12-22"):
    """Write a MIT/Stanford style batch (coverage.json + dict title + admissions)."""
    school_dir = root / "stanford"
    school_dir.mkdir(parents=True, exist_ok=True)
    cov = {
        "schema": "biology-v3",
        "discipline": "bio",
        "as_of": day,
        "schools": [{"school_key": "stanford", "status": "ok", "sample_size": 1}],
    }
    (root / "coverage.json").write_text(json.dumps(cov), encoding="utf-8")
    (school_dir / "programs.json").write_text(json.dumps([
        {"id": "stanford-biology-phd", "url": "https://biology.stanford.edu/academics/phd-program/graduate-admissions",
         "rotation_policy": {"status": "check_track", "count": None, "weeks_each": None}}
    ]), encoding="utf-8")
    person = {
        "id": "stanford-bio-0001",
        "school_key": "stanford",
        "school": "Stanford University",
        "as_of": day,
        "name": "Alice Chen",
        "official_profile": "https://biology.stanford.edu/people/alice-chen",
        "discipline_codes": ["bio"],
        "department": "Department of Biology",
        "title": {"value": "Professor of Biology", "source": "https://biology.stanford.edu/people/alice-chen"},
        "role_group": "professorial_or_core",
        "official_topics": [{"value": "Genetics", "source": "https://biology.stanford.edu/people/alice-chen"}],
        "subfields": ["遗传学"],
        "model_organisms": ["小鼠"],
        "biological_systems": ["基因"],
        "research_methods": ["计算生物学"],
        "disease_focus": ["肿瘤"],
        "research_statements": [{"quote": "Mouse genetics and cancer computation.", "source": "https://biology.stanford.edu/people/alice-chen"}],
        "facet_evidence": [{"field": "model_organisms", "value": "小鼠", "match": "Mouse", "statement_index": 0,
                            "source": "https://biology.stanford.edu/people/alice-chen"}],
        "group": {"links": {"lab": "https://chenlab.stanford.edu"}, "lab_sources": []},
        "lab_url": "https://chenlab.stanford.edu",
        "admissions": {
            "verified_notices": [{"year": 2026, "year_basis": "application_or_academic_cycle",
                                  "degree": "PhD", "status": "listed_recruiting",
                                  "source": "https://biology.stanford.edu/people/faculty/recruiting-2026-2027"}],
            "review": [{"quote": "Accepting students", "source": "https://biology.stanford.edu/people/alice-chen"}],
        },
        "publication_summary": {"scope": "profile_selection", "listed_count": 1},
    }
    paper = {
        "faculty_id": "stanford-bio-0001",
        "work_id": "pmid:12345678",
        "pmid": "12345678",
        "doi": "10.1000/bio.1",
        "title": "Mouse tumor genomics",
        "year": 2025,
        "venue": "Nature",
        "url": "https://pubmed.ncbi.nlm.nih.gov/12345678/",
        "citation": "Chen A. Mouse tumor genomics. Nature 2025. PMID: 12345678",
        "attribution": "listed_on_official_profile",
    }
    (school_dir / "faculty.jsonl").write_text(json.dumps(person, ensure_ascii=False) + "\n", encoding="utf-8")
    (school_dir / "publications.jsonl").write_text(json.dumps(paper, ensure_ascii=False) + "\n", encoding="utf-8")


def write_profiles_batch(root, day="2026-12-23"):
    """Write a 16-school profiles.py style batch (manifest.json + string title + no admissions)."""
    school_dir = root / "uw"
    school_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": "biology-v3",
        "discipline": "bio",
        "stage": "full",
        "observed_on": day,
        "schools": ["uw"],
        "counts": {"uw": {"requested": 1, "matched": 1}},
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    person = {
        "id": "uw-bio-0001",
        "school_key": "uw",
        "school": "University of Washington",
        "as_of": day,
        "name": "Bob Lee",
        "official_profile": "https://biology.washington.edu/people/bob-lee",
        "discipline_codes": ["bio"],
        "department": "Biology",
        "title": "Associate Professor",
        "role_group": "professorial_or_core",
        "official_topics": [],
        "subfields": ["神经科学"],
        "model_organisms": ["斑马鱼"],
        "biological_systems": ["神经系统"],
        "research_methods": ["显微成像"],
        "disease_focus": [],
        "research_statements": [{"quote": "Zebrafish neural circuits via microscopy.", "source": "https://biology.washington.edu/people/bob-lee"}],
        "facet_evidence": [],
        "group": {"links": {}, "lab_sources": []},
        "lab_url": None,
        "publication_summary": {"scope": "profile_selection", "listed_count": 1},
    }
    paper = {
        "faculty_id": "uw-bio-0001",
        "work_id": "local:abcdef0123456789abcdef01",
        "pmid": None,
        "doi": None,
        "title": "Zebrafish neural imaging",
        "year": 2024,
        "venue": "Neuron",
        "url": None,
        "citation": "Lee B. Zebrafish neural imaging. Neuron 2024.",
        "attribution": "listed_on_official_profile",
    }
    (school_dir / "faculty.jsonl").write_text(json.dumps(person, ensure_ascii=False) + "\n", encoding="utf-8")
    (school_dir / "publications.jsonl").write_text(json.dumps(paper, ensure_ascii=False) + "\n", encoding="utf-8")


class BioImportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pilot = Path(tmp.name) / "pilot"
        self.profiles = Path(tmp.name) / "profiles"
        write_pilot_batch(self.pilot)
        write_profiles_batch(self.profiles)

    def test_facet_whitelist_matches_crawler(self):
        sys.path.insert(0, str(ROOT.parent / "data_update"))
        try:
            from biology.facets import FACETS
            from biology.sources import TOPICS
        finally:
            sys.path.pop(0)
        for kind, entries in FACETS.items():
            self.assertTrue(set(entries) <= FACET_VALUES[kind], kind)
        self.assertTrue(set(TOPICS.values()) <= FACET_VALUES["subfields"])

    def test_load_merges_both_layouts_deterministically(self):
        sid, rows = load(self.pilot, self.profiles)
        self.assertEqual(sid, load(self.pilot, self.profiles)[0])
        self.assertEqual("2026-12-23", rows["snapshots"][0][0])
        self.assertEqual(2, len(rows["schools"]))
        self.assertEqual(2, len(rows["faculty"]))
        self.assertEqual(1, len(rows["admissions"]))  # Only verified_notices, never review.
        self.assertEqual(2, len(rows["faculty_publications"]))
        summary = audit(sid, rows)
        self.assertEqual(1, summary["schools"]["stanford"]["faculty"])
        self.assertEqual(1, summary["schools"]["uw"]["faculty"])

    def test_cs_importer_rejects_bio_batch(self):
        with self.assertRaises((FileNotFoundError, ValueError)):
            load_snapshot(self.pilot)

    def test_reject_invalid_batches(self):
        # Unknown facet value
        p = self.profiles / "uw" / "faculty.jsonl"
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec["model_organisms"] = ["未知物种"]
        p.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load(self.profiles)

        # Orphan publication
        write_profiles_batch(self.profiles)
        pub = self.profiles / "uw" / "publications.jsonl"
        w = json.loads(pub.read_text(encoding="utf-8"))
        w["faculty_id"] = "missing-id"
        pub.write_text(json.dumps(w, ensure_ascii=False) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load(self.profiles)

        # Duplicate faculty_id across two batches
        write_profiles_batch(self.profiles)
        with self.assertRaises(ValueError):
            load(self.profiles, self.profiles)

        # listed_count mismatch
        rec = json.loads((self.profiles / "uw" / "faculty.jsonl").read_text(encoding="utf-8"))
        rec["publication_summary"]["listed_count"] = 2
        (self.profiles / "uw" / "faculty.jsonl").write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load(self.profiles)

    @unittest.skipUnless(os.environ.get("MYSQL_TEST_COMMAND"), "disposable MySQL required")
    def test_atomic(self):
        cmd = json.loads(os.environ["MYSQL_TEST_COMMAND"])
        db = "test_bio_" + uuid.uuid4().hex
        subprocess.run(cmd + ["-e", "CREATE DATABASE " + db], check=True)
        self.addCleanup(subprocess.run, cmd + ["-e", "DROP DATABASE " + db], check=True)
        cmd = cmd + ["--database=" + db]
        subprocess.run(cmd, input=(ROOT / "bio_schema.sql").read_bytes(), check=True)
        sid, rows = load(self.pilot, self.profiles)
        self.assertTrue(insert(cmd, sid, rows))
        self.assertFalse(insert(cmd, sid, rows))
        verify(cmd, sid, rows)
        broken = dict(rows, faculty_facets=[("missing", "subfields", "遗传学")])
        with self.assertRaises(subprocess.CalledProcessError):
            insert(cmd, "f" * 64, broken)
        dsn = os.getenv("TEST_MYSQL_DSN", "")
        if dsn.endswith("/jiaoliu"):
            env = dict(os.environ, BIO_TEST_DSN=dsn.removesuffix("jiaoliu") + db + "?parseTime=true")
            subprocess.run(["go", "test", "-count=1", "-tags=integration", "./internal/discipline",
                            "-run", "TestBioSnapshot"], cwd=ROOT.parent / "backend", env=env, check=True)
